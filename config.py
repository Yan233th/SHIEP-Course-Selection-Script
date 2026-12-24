import re
from ipaddress import ip_address
from urllib.parse import urlsplit

DEFAULT_ORIGIN = "https://jw.shiep.edu.cn"
DEFAULT_PROJECT_ID = "1"


class ConfigError(Exception):
    pass


def require(condition, message="Invalid configuration"):
    if not condition:
        raise ConfigError(message)


def field(value, *, optional=False):
    require(isinstance(value, str) and (optional or value.strip()), "Fill in all required fields")
    require(not value or value.isprintable(), "Remove line breaks and control characters")
    return value.strip()


def identifier(value):
    require(type(value) in (str, int) and re.fullmatch(r"[a-zA-Z0-9_.-]+", str(value)), "Invalid ID")
    return str(value)


def identifiers(values):
    require(isinstance(values, list), "Expected a list of IDs")
    result = [identifier(v) for v in values]
    require(len(set(result)) == len(result), "Duplicate ID in list")
    return result


def cookie_value(key, value):
    value = field(value, optional=True)
    require(value.isascii() and not re.search(r'[\s;,"]', value), f"Enter only the value of {key}")
    return value


def inquiry_settings(config):
    inquiry = config.get("INQUIRY", {})
    return {
        "account": inquiry.get("account", ""),
        "projectId": str(inquiry.get("projectId", "")) or DEFAULT_PROJECT_ID,
        "semesterId": str(inquiry.get("semesterId", "")),
    }


def validate_config(config):
    """Check the shared TOML without rewriting IDs, credentials or unrelated fields."""
    eams_origin(config)
    users = config.get("USER_CONFIGS", [])
    require(isinstance(users, list), "USER_CONFIGS must be an array")
    require(isinstance(config.get("USE_PROXY", False), bool), "USE_PROXY must be a boolean")
    for key in ("proxies", "INQUIRY"):
        require(isinstance(config.get(key, {}), dict), f"{key} must be a table")
    for user in users:
        require(isinstance(user, dict))
        label = user.get("label", "")
        require(field(label) == label, "Remove leading or trailing spaces from the account name")
        cookies = user.get("cookies", {})
        require(
            isinstance(cookies, dict) and all(isinstance(v, str) for v in cookies.values()),
            "Cookie values must be strings",
        )
        tables = user.get("tables", [])
        require(isinstance(tables, list) and all(isinstance(t, dict) for t in tables))
        identifiers([t.get("profileId") for t in tables])
        for table in tables:
            field(table.get("name", ""), optional=True)
            identifiers(table.get("course_ids", []))
    require(len({u["label"] for u in users}) == len(users), "Account names must be unique")
    inquiry = inquiry_settings(config)
    field(inquiry["account"], optional=True)
    for key in ("projectId", "semesterId"):
        if inquiry[key]:
            identifier(inquiry[key])


def is_loopback(origin):
    host = urlsplit(origin).hostname
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def eams_origin(settings):
    origin = field(settings.get("EAMS_ORIGIN", DEFAULT_ORIGIN)).removesuffix("/")
    message = "Enter an HTTPS server address without a path. HTTP is only allowed on loopback"
    try:
        url = urlsplit(origin)
        port = url.port
    except ValueError as exc:
        raise ConfigError(message) from exc
    host = url.hostname
    require(host and re.fullmatch(r"[a-zA-Z0-9.:-]+", host) and port != 0, message)
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    require(origin.lower() == f"{url.scheme}://{authority}", message)
    require(url.scheme == "https" or (url.scheme == "http" and is_loopback(origin)), message)
    if (url.scheme, port) in {("https", 443), ("http", 80)}:
        authority = authority.rsplit(":", 1)[0]
    return f"{url.scheme}://{authority}"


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
