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


def check_response(status: int, text: str, delay: float, *, submitting: bool):
    if submitting:
        text = strip_scripts(text)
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


def _lesson_elected(page, course_id):
    """Read the submitted lesson's elected flag, or None if EAMS sent no update."""
    scripts = "\n".join(body for tag, body in _HIDDEN_HTML.findall(page) if tag.lower() == "script")
    updates = re.findall(
        r"""window\.electCourseTable\.lessons\(\s*\{\s*id\s*:\s*['"]?([\w.-]+)['"]?\s*\}\s*\)"""
        r"\s*\.update\(\s*\{([^{}]*)\}\s*\)",
        scripts,
    )
    if not updates:
        return None
    if len(updates) == 1:
        lesson, fields = updates[0]
        flags = re.findall(r"(?:^|,)\s*elected\s*:\s*(true|false)\s*(?=,|$)", fields)
        if (course_id is None or lesson == str(course_id)) and len(flags) == 1:
            return flags[0] == "true"
    raise EamsError("unknown", "Inconsistent lesson update. Check the portal before retrying")


def selection_receipt(text, delay=0, *, course_id=None):
    """Only accept explicit confirmations. Never echo remote HTML to the UI or logs."""
    page = text
    text = unescape(re.sub(r"<[^>]+>", "", strip_scripts(page)))
    text = re.sub(r"\s+", "", text).rstrip("。.!！")
    # The title before [course number] may itself contain words like 成功.
    named = re.fullmatch(r"(.*?)\[[\w.-]+\](选课成功|选课失败.*)", text)
    title, text = named.groups() if named else ("", text)
    if re.search(r"(?:选课|退课|操作)(?:成功|失败)|是否|[?？]", title):
        raise EamsError("unknown", "Result unclear. Check the portal before retrying")
    success = re.fullmatch(r"success|(?:选课|操作)?成功(?:[：:]?1门)?", text, re.I) is not None
    elected = _lesson_elected(page, course_id) if named or success else None
    if elected is not None and elected != success:
        raise EamsError("unknown", "Inconsistent enrollment confirmation. Check the portal before retrying")
    if success:
        return "selected", "Enrolled"

    # Match the complete explanation, never a keyword in a question or a note.
    detail = re.sub(r"^(?:选课|操作)失败[：:,，]?", "", text)
    declined = detail != text
    # A repeated title identifies the course. The update tells us whether this section is enrolled.
    previous = re.fullmatch(r"[您你]?已经?选过(.+)", detail)
    if declined and previous and (
        previous[1] == "该课程的其他教学班" or (previous[1] == title and elected is False)
    ):
        raise EamsError("rejected", "Already enrolled in a different section")
    lesson = r"(?:该门?课程?|该教学班)"
    if not named and re.fullmatch(rf"(?:[您你]?已经?选过{lesson}?|{lesson}[您你]?已经?选过)了?", detail):
        return "already", "Already enrolled"
    if re.fullmatch(
        r"(?:与(?:其他|已选)(?:课程|教学班)|已经?选过的其他课程与这门课)?"
        r"(?:(?:上课|选课|课程)?时间|课程|选课)?(?:有|发生|存在)?冲突",
        detail,
    ):
        raise EamsError("conflict", "Course conflict")

    reached = r"(?:已经?)?(?:达到?|超过|超出)"
    if re.fullmatch(
        rf"(?:选课)?学分(?:已经?满|{reached}上限)|{reached}(?:选课)?学分上限",
        detail,
    ) or (declined and detail in {"学分限制", "学分上限"}):
        raise EamsError("rejected", "Credit limit exceeded")
    seats = r"(?:名额|人数|容量)"
    if re.fullmatch(
        r"(?:(?:\d+(?:\.\d+)?学分|已经?选过其他课程)[，,])?"
        r"(?:[本该]?(?:教学班|课程))?(?:选课|已选)?"
        rf"(?:{seats}?已经?满员?|{seats}{reached}(?:上限|限制)|{reached}(?:选课)?{seats}上限)",
        detail,
    ) or (declined and re.fullmatch(rf"(?:教学班)?{seats}上限", detail)):
        raise EamsError("full", "Course full")
    if re.fullmatch(r"(?:不符合|不满足)选课(?:条件|要求)|没有选课资格|不在选课范围内?|先修课未通过", detail):
        raise EamsError("rejected", "Enrollment declined. Check the course requirements")

    # A mixed reply must not start an indefinite wait or another submission.
    if not re.search(r"成功|success|选过|是否|[?？]", text, re.I):
        if "当前选课不开放" in text or "选课尚未开始" in text or "不在选课时间" in text:
            raise EamsError("closed", "Enrollment is closed", delay)
        # A gateway may serve a 503 error page with HTTP 200.
        if re.fullmatch(r"服务暂不可用(?:（503）|\(503\))?", detail) or re.match(
            r"(?:HTTP)?503(?:Service(?:Temporarily)?Unavailable|$)", detail, re.I
        ):
            raise EamsError("unavailable", "Registrar unavailable", delay)
        if re.search(r"失败|错误|fail|error", text, re.I):
            raise EamsError("error", "Enrollment request failed", delay)
    raise EamsError("unknown", "Result unclear. Check the portal before retrying")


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
        return text

    async def select(self, profile, course_id):
        text, delay = await self.request(
            "!batchOperator.action",
            params={"profileId": profile},
            data={"optype": "true", "operator0": f"{course_id}:true:0"},
            timeout=1.5,
        )
        return selection_receipt(text, delay, course_id=course_id)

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
