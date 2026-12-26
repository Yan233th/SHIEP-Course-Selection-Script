"""One authenticated registrar session per account, shared by both interfaces."""

import asyncio
import re
import time
from email.utils import parsedate_to_datetime
from html import unescape
from http.cookies import CookieError
from urllib.parse import urlsplit

import aiohttp
from aiohttp_socks import (
    ProxyConnectionError,
    ProxyConnector,
    ProxyError,
    ProxyTimeoutError,
)

from shiep.config import DEFAULT_PROJECT_ID, eams_origin, inquiry_settings, is_loopback
from shiep.course_data import course_info, parse_course_json, parse_profiles, parse_term, profile_ids, seat_counts

ACCOUNT_GAP = 0.2
_HIDDEN_HTML = re.compile(r"<!--.*?-->|<(script|style)\b[^>]*>(.*?)</\1>", re.I | re.S)


def request_headers(origin):
    return {
        "Accept": "text/html, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        "Connection": "keep-alive",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Cache-Control": "no-cache",
        "Origin": origin,
        "Referer": f"{origin}/eams/stdElectCourse!defaultPage.action",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
        "X-Requested-With": "XMLHttpRequest",
    }


class EamsError(Exception):
    """A safe explanation for callers. Never include cookies, URLs or response HTML."""

    def __init__(self, code: str, message: str, retry_after: float = 0, *, transient: bool = False):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after
        self.transient = transient or code in {"limited", "unavailable", "network"}


def retry_after(value: str) -> float:
    if value.isdecimal() and len(value) <= 10:
        return int(value)
    try:
        return max(0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def strip_scripts(text):
    return _HIDDEN_HTML.sub("", text)


def _receipt_html(page):
    # The names listed under a conflict can themselves contain result keywords.
    return re.sub(r"<dd\b[^>]*>.*?</dd\s*>", "", strip_scripts(page), flags=re.I | re.S)


def check_response(status: int, text: str, delay: float, *, submitting: bool):
    if submitting:
        text = _receipt_html(text)
    if (
        300 <= status < 400
        or status in (401, 403)
        or re.search(
            r'请(先|重新)?登[录陆]|登录已失效|会话已经?被?过期|<input\b[^>]*type\s*=\s*["\']?password\b', text, re.I
        )
    ):
        raise EamsError("expired", "Session expired or access denied. Check your cookies")
    if status == 429 or "过快" in text or "请求过于频繁" in text:
        raise EamsError("limited", "Rate limit reached. Pausing this account", delay)
    transient = status == 408 or status >= 500
    if status == 503 or (submitting and transient):
        raise EamsError("unavailable", f"Registrar unavailable (HTTP {status})", delay)
    if status != 200:
        code = "unknown" if submitting and status < 300 else "error"
        raise EamsError(code, f"Registrar returned HTTP {status}", delay, transient=transient)


def _scripts(page):
    return "\n".join(body for tag, body in _HIDDEN_HTML.findall(page) if tag.lower() == "script")


def _elected_ids(page) -> set[str] | None:
    """Read the enrollment snapshot on a table page without running its scripts."""
    scripts = _scripts(page)
    if len(re.findall(r"\bvar\s+electedIds\s*=\s*\{\s*\}", scripts)) != 1:
        return None
    ids = re.findall(r"""\belectedIds\s*\[\s*(["'])l([\w.-]+)\1\s*\]\s*=\s*true\s*(?=;|$)""", scripts, re.M)
    # An incomplete snapshot cannot establish that a particular lesson is absent.
    if len(ids) != len(re.findall(r"\belectedIds\s*\[", scripts)):
        return None
    return {lesson for _, lesson in ids}


def _lesson_elected(page, course_id):
    """Distinguish an absent lesson update from an unreadable or contradictory one."""
    parts = re.split(r"window\s*\.\s*electCourseTable\s*\.\s*lessons\s*\(", _scripts(page))
    if len(parts) == 1:
        return None
    update = re.match(
        r"""\s*\{\s*(?:id|"id"|'id')\s*:\s*(['"]?)([\w.-]+)\1\s*\}\s*\)"""
        r"\s*\.\s*update\s*\(\s*\{([^{}]*)\}\s*\)",
        parts[1],
    )
    if len(parts) == 2 and update:
        _, lesson, fields = update.groups()
        flags = re.findall(r"""(?:^|,)\s*(?:elected|"elected"|'elected')\s*:\s*(true|false)\s*(?=,|$)""", fields)
        if (course_id is None or lesson == str(course_id)) and len(flags) == 1:
            return flags[0] == "true"
    raise EamsError("unknown", "Inconsistent lesson update. Check the portal before retrying")


def _contains(text, *phrases):
    return any(phrase in text for phrase in phrases)


def _receipt_rows(page):
    """Keep batch notices separate from the title and result of the submitted lesson."""
    for row in re.split(r"</?tr\b[^>]*>", _receipt_html(page), flags=re.I):
        text = unescape(re.sub(r"<[^>]+>", "", row))
        text = re.sub(r"\s+", "", text).rstrip("。.!！")
        number = re.search(r"\[[\w.-]+\](?=选课成功|选课失败)", text)
        if number:
            yield text[:number.start()], text[number.end():]
        elif text:
            yield None, text


def _inconclusive(text):
    if _contains(text, "是否", "?", "？", "处理中", "正在排队", "排队中", "退课成功", "退课失败"):
        return True
    if "结果" in text.partition("等待")[2] or _contains(text, "成功率", "成功0门", "成功:0门", "成功：0门"):
        return True

    # Only a negation attached to the claim matters. A full class can still say "未能选上".
    claims = ("发现", "检测", "查询", "判断", "确认", "成功", "选课成功", "操作成功", "选过", "达", "超", "满")
    for negation in ("未", "未能", "没有", "无法", "并非", "不代表"):
        if any(part.startswith(claims) for part in text.split(negation)[1:]):
            return True
    for prefix in text.split("冲突")[:-1]:
        prefix = prefix.removesuffix("时间")
        if prefix.endswith(("上课", "选课", "课程")):
            prefix = prefix[:-2]
        if prefix.endswith(("无", "不", "不存在", "没有", "未发生")):
            return True
    return False


def _confirms_enrollment(text):
    # Accept a greeting and trailing advice, but not wishes or conditional instructions.
    if text.startswith(("恭喜", "祝贺", "你", "您")):
        text = text.removeprefix("恭喜").removeprefix("祝贺").lstrip("你您，,！!")
        text = text.removeprefix("已经").removeprefix("已")
    text = text.lower()
    for confirmation in ("选课成功了", "操作成功了", "选课成功", "操作成功", "成功", "success"):
        if text.startswith(confirmation):
            rest = text[len(confirmation):]
            return not rest or rest[0] in "，,。！!；;：:" or rest.startswith(("请", "1门"))
    return False


def _limit_reason(rows) -> EamsError | None:
    # A batch seat limit alone means full. A lesson's own refusal takes precedence.
    lesson_failed = any(row.startswith("选课失败") for row in rows)
    seat_limit = False
    for row in rows:
        declined = row.startswith(("选课失败", "操作失败"))
        batch_notice = row.startswith("操作失败")
        # Keep a limit with its subject. "2学分，选课人数已达上限" only limits seats.
        for clause in re.split(r"[，,。；;：:！!]", row):
            filled = _contains(clause.replace("满足", ""), "已满", "已经满", "满员")
            limit = _contains(clause, "上限", "限制", "限额")
            reached = declined or _contains(clause, "已达", "达到", "超过", "超出")
            if not filled and not (limit and reached):
                continue
            seats = _contains(clause, "人数", "名额", "容量")
            if "学分" in clause and not seats:
                return EamsError("rejected", "Credit limit exceeded")
            if (filled or seats) and not (batch_notice and lesson_failed):
                seat_limit = True
    if seat_limit:
        return EamsError("full", "Course full")
    return None


def _failure_reason(rows, delay) -> EamsError | None:
    """Check all rows for a definitive refusal before treating a seat limit as retryable."""
    text = "，".join(rows)
    if _contains(
        text, "当前选课不开放", "选课未开始", "选课尚未开始", "选课时间未开始",
        "选课时间尚未开始", "不在选课时间", "未到选课时间",
    ):
        return EamsError("closed", "Enrollment is closed", delay)

    for row in rows:
        detail = row.removeprefix("操作失败").removeprefix("选课失败").lstrip("：:,，")
        gateway = detail.lower().removeprefix("http")
        if (
            gateway == "503" or gateway.startswith("503service")
            or _contains(detail, "服务暂不可用（503）", "服务暂不可用(503)")
        ):
            return EamsError("unavailable", "Registrar unavailable", delay)

    # Failure to check a rule says nothing about eligibility.
    for row in rows:
        before_failure = row.rpartition("失败")[0]
        if _contains(row.lower(), "错误", "error", "fail") or _contains(before_failure, "检查", "查询", "获取", "检测"):
            return EamsError("error", "Enrollment request failed", delay)

    for suffix in text.split("冲突")[1:]:
        if suffix.startswith(("检查", "检测")) and suffix[2:].lstrip("：:").startswith(("通过", "已通过")):
            continue
        return EamsError("conflict", "Course conflict")
    if _contains(
        text, "不符合选课条件", "不符合选课要求", "不满足选课条件", "不满足选课要求",
        "没有选课资格", "不在选课范围", "先修课未通过", "匹配不到授课对象组", "匹配不到合适的授课对象组",
        "只开放给班级", "只开放给：班级", "只开放给:班级",
    ):
        return EamsError("rejected", "Enrollment declined. Check the course requirements")

    return _limit_reason(rows)


def selection_receipt(text, delay=0, *, course_id=None):
    """Read the visible outcome and cross-check the optional lesson update."""
    page = text
    unclear = EamsError("unknown", "Result unclear. Check the portal before retrying")
    title = None
    rows = []
    for name, row in _receipt_rows(page):
        if name is not None:
            if title is not None or _contains(
                name, "选课成功", "选课失败", "退课成功", "退课失败", "操作成功", "操作失败", "是否", "?", "？",
            ):
                raise unclear
            title = name
        rows.append(row)

    text = "，".join(rows)
    if _inconclusive(text):
        raise unclear
    elected = _lesson_elected(page, course_id)
    declined = any(row.startswith(("选课失败", "操作失败")) for row in rows)
    failure = _failure_reason(rows, delay)
    if any(_confirms_enrollment(row) for row in rows):
        if elected is False or failure or "失败" in text:
            raise unclear
        return "selected", "Enrolled"
    if declined and elected is True:
        raise unclear

    _, previous, subject = text.partition("已经选过")
    if not previous:
        _, previous, subject = text.partition("已选过")
    subject = subject.removeprefix("了")
    if previous and not subject.startswith(("的", "其他课程")):
        # A course title alone cannot identify the section already held.
        subject = re.split(r"[，,。；;：:！!]", subject, maxsplit=1)[0]
        subject = subject.removesuffix("了").strip("《》“”")
        if declined and "该课程的其他教学班" in subject:
            raise EamsError("rejected", "Already enrolled in a different section")
        if declined and title and subject == title and elected is False:
            # The failed attempt sets elected:false even for a section already held.
            raise EamsError("duplicate", "Already enrolled in this course")
        this_lesson = subject in ("", "该课", "该门课", "该课程", "该门课程", "该教学班")
        if this_lesson and title is None and not failure and elected is not False:
            return "already", "Already enrolled"
        raise unclear

    if elected is True or _contains(text.lower(), "成功", "success"):
        raise unclear
    if failure:
        raise failure
    if "失败" in text and "选过" not in text:
        raise EamsError("error", "Enrollment request failed", delay)
    raise unclear


def proxy_connector(config, origin):
    if not config.get("USE_PROXY") or is_loopback(origin):
        return None
    try:
        address = config["proxies"]["all"]
        url = urlsplit(address)
        if url.scheme == "socks5h":
            # aiohttp-socks takes remote DNS as an option on a socks5 URL.
            return ProxyConnector.from_url(url._replace(scheme="socks5").geturl(), rdns=True)
        return ProxyConnector.from_url(address)
    except (KeyError, TypeError, ValueError) as exc:
        raise EamsError("proxy", "Invalid proxy address. Check the proxy settings") from exc


class Registrar:
    def __init__(self, config, user):
        self.config = config
        self.user = user
        self.origin = eams_origin(config)
        self.base = self.origin + "/eams/stdElectCourse"
        self._elected = {}

    async def __aenter__(self):
        cookies = self.user.get("cookies")
        if not cookies or not cookies.get("JSESSIONID") or not cookies.get("SERVERNAME"):
            raise EamsError("missing", "Enter JSESSIONID and SERVERNAME")
        connector = proxy_connector(self.config, self.origin)
        try:
            self.session = aiohttp.ClientSession(
                connector=connector, headers=request_headers(self.origin), cookies=cookies
            )
        except (TypeError, ValueError, CookieError) as exc:
            if connector:
                await connector.close()
            raise EamsError("missing", "Invalid cookie format") from exc
        return self

    async def __aexit__(self, *args):
        await self.session.close()

    async def request(self, suffix, *, params=None, data=None, timeout=5) -> tuple[str, float]:
        submitting = data is not None
        try:
            async with self.session.request(
                "POST" if submitting else "GET",
                self.base + suffix,
                params=params,
                data=data,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as response:
                text = await response.text(encoding="utf-8", errors="replace")
                delay = retry_after(response.headers.get("Retry-After", ""))
                check_response(response.status, text, delay, submitting=submitting)
                return text, delay
        except aiohttp.ClientSSLError as exc:
            raise EamsError("tls", "TLS connection failed. Check the certificate and network") from exc
        except ProxyError as exc:
            # SOCKS5 unreachable, refused or TTL expired, and HTTP CONNECT gateway failures.
            if exc.error_code in {0x03, 0x04, 0x05, 0x06, 502, 503, 504}:
                raise EamsError("network", "The proxy could not reach the registrar") from exc
            raise EamsError("proxy", "Proxy connection failed. Check the proxy settings") from exc
        except (ProxyConnectionError, ProxyTimeoutError, asyncio.IncompleteReadError) as exc:
            code = "network" if submitting else "proxy"
            raise EamsError(code, "Proxy connection failed. Check the proxy settings", transient=True) from exc
        except aiohttp.ClientConnectorError as exc:
            raise EamsError("network", "Cannot reach the registrar. Check your network or VPN") from exc
        except (TimeoutError, aiohttp.ClientError, OSError) as exc:
            raise EamsError("network", "Connection failed or timed out. Check network or VPN") from exc

    async def enter(self):
        text, _ = await self.request(".action")
        if not text.strip():
            raise EamsError("invalid", "Empty enrollment page. Could not verify the session")

    async def tables(self):
        text, _ = await self.request("!innerIndex.action", params={"projectId": DEFAULT_PROJECT_ID})
        return parse_profiles(text)

    async def activate(self, profile):
        text, _ = await self.request("!defaultPage.action", params={"electionProfile.id": profile})
        if not text.strip():
            raise EamsError("invalid", "Could not load the table. No courses submitted")
        self._elected[profile] = _elected_ids(text)
        return text

    async def select(self, profile, course_id):
        try:
            text, delay = await self.request(
                "!batchOperator.action",
                params={"profileId": profile},
                data={"optype": "true", "operator0": f"{course_id}:true:0"},
                timeout=1.5,
            )
            result = selection_receipt(text, delay, course_id=course_id)
        except EamsError as exc:
            if exc.code in {"network", "unavailable"}:
                # The registrar may have taken the seat before the response was lost.
                self._elected.pop(profile, None)
            if exc.code != "duplicate":
                raise
            return await self._resolve_duplicate(profile, course_id)
        held = self._elected.get(profile)
        if held is not None:
            held.add(str(course_id))
        return result

    async def _resolve_duplicate(self, profile, course_id):
        unclear = "Could not verify the enrolled section. Check the portal before retrying"
        if profile not in self._elected:
            await asyncio.sleep(ACCOUNT_GAP)
            try:
                await self.activate(profile)
            except EamsError as exc:
                # A failed verification must not trigger another enrollment POST.
                if exc.transient or exc.code in {"error", "invalid"}:
                    raise EamsError("unknown", unclear, exc.retry_after) from exc
                raise
        held = self._elected[profile]
        if not held:
            raise EamsError("unknown", unclear)
        if str(course_id) in held:
            return "already", "Already enrolled"
        raise EamsError("rejected", "Already enrolled in a different section")

    async def lessons(self, profile):
        text, _ = await self.request("!data.action", params={"profileId": profile}, timeout=10)
        try:
            rows = parse_course_json(text, list)
            if any(row.get("id") in (None, "") for row in rows):
                raise ValueError
            return rows
        except (ValueError, RecursionError) as exc:
            raise EamsError("invalid", "Could not read the course catalog") from exc

    async def enrollments(self, project_id, semester_id):
        params = {"projectId": project_id, "semesterId": semester_id}
        text, _ = await self.request("!queryStdCount.action", params=params, timeout=10)
        try:
            return seat_counts(parse_course_json(text, dict))
        except (ValueError, RecursionError) as exc:
            raise EamsError("invalid", "Invalid enrollment counts. Check the semester settings") from exc


async def fetch_enrollments(config, client=None):
    """Fetch the entire term once, reusing the catalog session when it belongs to this account."""
    settings = inquiry_settings(config)
    label = settings["account"]
    if not label or not settings["semesterId"]:
        raise EamsError("missing", "Choose an account and enter a semester ID in Inquiry")
    user = next((u for u in config.get("USER_CONFIGS", []) if u.get("label") == label), None)
    if user is None:
        raise EamsError("missing", "Inquiry account not found. Check your settings")
    if client is not None and client.user is user:
        return await client.enrollments(settings["projectId"], settings["semesterId"])
    async with Registrar(config, user) as inquiry:
        return await inquiry.enrollments(settings["projectId"], settings["semesterId"])


async def validate_account(config, user):
    try:
        async with Registrar(config, user) as client:
            await client.enter()
    except EamsError as exc:
        return {"status": exc.code, "message": str(exc)}
    return {"status": "valid", "message": "Verified"}


async def catalog(config, user, profiles=None):
    """Keep accessible tables and return their courses even if counts are unavailable."""
    if profiles is None:
        profiles = profile_ids(user)
    if not profiles:
        raise EamsError("missing", "Add a course table first")
    tables = {}
    terms = []
    warnings = []
    async with Registrar(config, user) as client:
        await client.enter()
        for i, profile in enumerate(profiles):
            if i:
                await asyncio.sleep(ACCOUNT_GAP)
            try:
                page = await client.activate(profile)
                tables[profile] = await client.lessons(profile)
                term = parse_term(page)
                if term and term not in terms:
                    terms.append(term)
            except EamsError as exc:
                if exc.code not in {"invalid", "error"}:
                    raise
                warnings.append(f"Table {profile} · {exc}")
        if not tables:
            raise EamsError("invalid", " / ".join(warnings))
        enrollments = {}
        if config.get("INQUIRY", {}).get("account"):
            try:
                enrollments = await fetch_enrollments(config, client)
            except EamsError as exc:
                warnings.append(f"Seat counts unavailable · {exc}")
    if len(terms) > 1:
        warnings.append("Tables have different terms. Load one table to detect its semester")
    return {
        "tables": {pid: [course_info(row) for row in rows] for pid, rows in tables.items()},
        "term": terms[0] if len(terms) == 1 else None,
        "counts": enrollments,
        "warnings": warnings,
    }
