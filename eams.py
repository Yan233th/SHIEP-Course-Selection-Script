"""One authenticated registrar session per account, shared by both interfaces."""

import asyncio
import re
import time
from email.utils import parsedate_to_datetime
from http.cookies import CookieError

import aiohttp
from aiohttp_socks import ProxyConnectionError, ProxyConnector, ProxyError, ProxyTimeoutError

from config import DEFAULT_ORIGIN, eams_origin, request_headers
from course_data import course_info, parse_course_json, profile_ids

ACCOUNT_GAP = 0.2


class EamsError(Exception):
    """A safe explanation for callers. Never include cookies, URLs or response HTML."""

    def __init__(self, code: str, message: str, retry_after: float = 0):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


def retry_after(value: str) -> float:
    if value.isdecimal() and len(value) <= 10:
        return int(value)
    try:
        return max(0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def check_response(status: int, text: str, delay: float, *, submitting: bool):
    if (
        300 <= status < 400
        or status in (401, 403)
        or re.search(
            r'请(先|重新)?登[录陆]|登录已失效|<input\b[^>]*type\s*=\s*["\']?password\b', text, re.I
        )
    ):
        raise EamsError("expired", "登录失效或无权访问，请检查 Cookie")
    if status == 429 or "过快" in text or "请求过于频繁" in text:
        raise EamsError("limited", "请求过快，暂停该账号", delay)
    if status == 503:
        raise EamsError("unavailable", "教务系统暂不可用（503）", delay)
    if status != 200:
        code = "unknown" if submitting and (status >= 500 or status < 300 or status == 408) else "rejected"
        raise EamsError(code, f"教务系统返回 HTTP {status}")
    if "当前选课不开放" in text or "选课尚未开始" in text or "不在选课时间" in text:
        raise EamsError("closed", "当前选课不开放")


def selection_receipt(text):
    """Only accept explicit confirmations. Never echo remote HTML to the UI or logs."""
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>|\s+", "", text)
    if "已经选过" in text or "已选过该" in text:
        return "already", "已经选过"
    if "冲突" in text:
        raise EamsError("conflict", "选课冲突")
    if "学分" in text and any(word in text for word in ("限制", "超过", "上限", "已达")):
        raise EamsError("rejected", "超出学分限制")
    if any(word in text for word in ("已满", "人数已达", "人数已经达到", "人数上限", "容量上限")):
        raise EamsError("full", "名额已满")
    if any(word in text.lower() for word in ("失败", "错误", "上限", "已达", "已经达到", "fail", "error")):
        raise EamsError("rejected", "教务系统拒绝选课，请检查选课条件")
    if re.search(r"(?:未|不)(?:能)?(?:选课|操作)?成功|成功[：:]?0门", text):
        raise EamsError("unknown", "无法确认是否选中，请到教务系统核对")
    if any(word in text for word in ("选课成功", "操作成功")) or text.lower() in (
        "成功",
        "success",
    ):
        return "selected", "选课成功"
    raise EamsError("unknown", "无法确认选课结果，请到教务系统核对")


class Registrar:
    def __init__(self, config, user):
        self.config = config
        self.user = user
        self.origin = eams_origin(config)
        self.base = self.origin + "/eams/stdElectCourse"

    async def __aenter__(self):
        cookies = self.user.get("cookies")
        if not cookies or not cookies.get("JSESSIONID") or not cookies.get("SERVERNAME"):
            raise EamsError("missing", "请填写 JSESSIONID 和 SERVERNAME")
        connector = None
        # The loopback registrar must remain local even when previewing proxy settings.
        if self.origin == DEFAULT_ORIGIN and self.config.get("USE_PROXY"):
            try:
                connector = ProxyConnector.from_url(self.config["proxies"]["all"])
            except (KeyError, TypeError, ValueError) as exc:
                raise EamsError("proxy", "代理地址无效，请检查代理设置") from exc
        try:
            self.session = aiohttp.ClientSession(
                connector=connector, headers=request_headers(self.origin), cookies=cookies
            )
        except (TypeError, ValueError, CookieError) as exc:
            if connector:
                await connector.close()
            raise EamsError("missing", "Cookie 格式不正确") from exc
        return self

    async def __aexit__(self, *args):
        await self.session.close()

    async def request(self, suffix, *, params=None, data=None, timeout=5):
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
                check_response(
                    response.status,
                    text,
                    retry_after(response.headers.get("Retry-After", "")),
                    submitting=submitting,
                )
                return text
        except aiohttp.ClientSSLError as exc:
            raise EamsError("tls", "TLS 连接失败，请检查证书和网络") from exc
        except (ProxyConnectionError, ProxyError, ProxyTimeoutError) as exc:
            raise EamsError("proxy", "代理连接失败，请检查代理设置") from exc
        except aiohttp.ClientConnectorError as exc:
            raise EamsError("network", "无法连接教务系统，请检查网络或校园 VPN") from exc
        except (TimeoutError, aiohttp.ClientError, OSError) as exc:
            if submitting:
                raise EamsError("unknown", "未收到完整的选课结果，请到教务系统核对") from exc
            raise EamsError("network", "请求超时或连接中断，请检查网络或校园 VPN") from exc

    async def enter(self):
        text = await self.request(".action")
        if not text.strip():
            raise EamsError("invalid", "选课入口返回空白页面，无法验证登录状态")

    async def activate(self, profile):
        text = await self.request("!defaultPage.action", params={"electionProfile.id": profile})
        if not text.strip():
            raise EamsError("rejected", "课表未能加载，未提交选课")

    async def select(self, profile, course_id):
        text = await self.request(
            "!batchOperator.action",
            params={"profileId": profile},
            data={"optype": "true", "operator0": f"{course_id}:true:0"},
        )
        return selection_receipt(text)

    async def lessons(self, profile):
        text = await self.request("!data.action", params={"profileId": profile}, timeout=10)
        try:
            rows = parse_course_json(text, list)
            if any(row.get("id") in (None, "") for row in rows):
                raise ValueError
            return rows
        except (ValueError, RecursionError) as exc:
            raise EamsError("invalid", "无法解析课程目录") from exc

    async def enrollments(self):
        params = self.config.get("ENROLLMENT_DATA_API_PARAMS", {})
        if not all(params.get(key) for key in ("projectId", "semesterId")):
            raise EamsError("missing", "请填写项目 ID 和学期 ID 后查询余量")
        text = await self.request("!queryStdCount.action", params=params, timeout=10)
        try:
            return parse_course_json(text, dict)
        except (ValueError, RecursionError) as exc:
            raise EamsError("invalid", "无法解析选课人数，请检查学期设置") from exc


def inquiry_account(config):
    user = config.get("INQUIRY_USER_DATA")
    if user:
        return user
    return next(iter(config.get("USER_CONFIGS", [])), {})


async def validate_account(config, user):
    try:
        async with Registrar(config, user) as client:
            await client.enter()
    except EamsError as exc:
        return {"status": exc.code, "message": str(exc)}
    return {"status": "valid", "message": "验证通过"}


async def catalog(config, user, profiles=None):
    """Keep accessible tables and return their courses even if counts are unavailable."""
    if profiles is None:
        profiles = profile_ids(user)
    if not profiles:
        raise EamsError("missing", "请先添加选课表")
    tables = {}
    warnings = []
    async with Registrar(config, user) as client:
        await client.enter()
        for i, profile in enumerate(profiles):
            if i:
                await asyncio.sleep(ACCOUNT_GAP)
            try:
                await client.activate(profile)
                tables[profile] = await client.lessons(profile)
            except EamsError as exc:
                if exc.code not in {"closed", "invalid", "rejected"}:
                    raise
                warnings.append(f"课表 {profile} · {exc}")
        if not tables:
            raise EamsError("invalid", " / ".join(warnings))
        try:
            enrollments = await client.enrollments()
        except EamsError as exc:
            warnings.append(f"余量未知 · {exc}")
            enrollments = {}
    return {
        "tables": {pid: [course_info(row, enrollments) for row in rows] for pid, rows in tables.items()},
        "warnings": warnings,
    }
