"""Shared TOML format, validation and atomic saves."""

import os
import re
import tomllib
from ipaddress import ip_address
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import tomli_w

DEFAULT_ORIGIN = "https://jw.shiep.edu.cn"
DEFAULT_PROJECT_ID = "1"
DEFAULT_MAX_ATTEMPTS = 10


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


def lesson_ids(plan):
    for entry in plan:
        if isinstance(entry, list):
            yield from entry
        else:
            yield entry


def course_plan(values):
    """Normalize lesson IDs while preserving the order and boundaries of fallback groups."""
    require(isinstance(values, list), "Expected a list of course IDs")
    plan = []
    for value in values:
        if isinstance(value, list):
            require(len(value) >= 2, "A fallback group needs at least two choices")
            plan.append(identifiers(value))
        else:
            plan.append(identifier(value))
    ids = list(lesson_ids(plan))
    require(len(ids) == len(set(ids)), "Each course may appear only once per table")
    return plan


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
    attempts = config.get("MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS)
    require(type(attempts) is int and attempts > 0, "MAX_ATTEMPTS must be a positive integer")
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
            course_plan(table.get("course_ids", []))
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


def parse_config(raw: bytes) -> dict:
    """Upgrade legacy inquiry settings in memory. Only an explicit save writes the file."""
    config = tomllib.loads(raw.decode())
    if "INQUIRY_USER_DATA" in config or "ENROLLMENT_DATA_API_PARAMS" in config:
        _migrate_inquiry(config)
    validate_config(config)
    return config


def _migrate_inquiry(config):
    if "INQUIRY" in config:
        raise ValueError("Cannot combine INQUIRY with legacy inquiry settings")
    inquiry = config["INQUIRY"] = config.pop("ENROLLMENT_DATA_API_PARAMS", {})
    legacy = config.pop("INQUIRY_USER_DATA", {})
    users = config.setdefault("USER_CONFIGS", [])
    if not isinstance(legacy, dict) or not isinstance(inquiry, dict) or not isinstance(users, list):
        raise ValueError("Invalid legacy inquiry settings")
    if not legacy:
        if users:
            inquiry["account"] = users[0]["label"]
        return

    # A query-only entry must never introduce a new submission on upgrade.
    if any(table.get("course_ids") for table in legacy.get("tables", [])):
        raise ValueError("Review planned courses in INQUIRY_USER_DATA before migrating")
    profiles = legacy.pop("profileId", [])
    if not isinstance(profiles, list):
        profiles = [profiles]
    cookies = legacy.get("cookies", {})
    user = None
    if legacy.keys() <= {"label", "cookies"} and cookies.get("JSESSIONID") and cookies.get("SERVERNAME"):
        user = next((u for u in users if u.get("cookies") == cookies), None)
    if user is None:
        user = legacy
        label = legacy.get("label") or "Inquiry"
        names = {u["label"] for u in users}
        name = label
        suffix = 2
        while name in names:
            name = f"{label} ({suffix})"
            suffix += 1
        user["label"] = name
        users.append(user)
    inquiry["account"] = user["label"]
    tables = user.setdefault("tables", [])
    existing = {str(table["profileId"]) for table in tables}
    for pid in profiles:
        if str(pid) and str(pid) not in existing:
            tables.append({"profileId": str(pid), "course_ids": []})
            existing.add(str(pid))


def write_config(path: Path, config_data: dict):
    """Create or replace a private TOML file. Keep existing symlinks intact."""
    path = path.resolve(strict=path.is_symlink())
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            tomli_w.dump(config_data, temp)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
