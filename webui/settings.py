"""Read the CLI's TOML, exposing editable fields and write-only credentials to the web UI."""

import re
import tomllib
from hashlib import sha256
from urllib.parse import urlsplit

from config import DEFAULT_ORIGIN
from config_loader import write_config
from course_data import profile_ids


class ConfigError(Exception):
    pass


class StaleConfig(ConfigError):
    pass


def require(condition, message="配置格式不正确"):
    if not condition:
        raise ConfigError(message)


def field(value, *, optional=False):
    require(isinstance(value, str) and (optional or value.strip()), "请填写必填项")
    require(not value or value.isprintable(), "请移除换行符或控制字符")
    return value.strip()


def identifier(value):
    require(type(value) in (str, int) and re.fullmatch(r"[a-zA-Z0-9_.-]+", str(value)), "ID 格式不正确")
    return str(value)


def identifiers(values):
    require(isinstance(values, list), "ID 需为列表")
    result = [identifier(v) for v in values]
    require(len(set(result)) == len(result), "同一列表内的 ID 不能重复")
    return result


def get_user(config, label):
    if label is None and config.get("INQUIRY_USER_DATA"):
        return config["INQUIRY_USER_DATA"]
    for user in config.get("USER_CONFIGS", []):
        if user["label"] == label:
            return user
    raise ConfigError("找不到该账号")


def account_view(user, *, inquiry=False):
    require(isinstance(user, dict))
    cookies = user.get("cookies", {})
    require(
        isinstance(cookies, dict) and all(isinstance(v, str) for v in cookies.values()),
        "Cookie 值需为字符串",
    )
    label = user.get("label", "查询账号" if inquiry else "")
    require(field(label) == label, "账号名称首尾不能有空格")
    data = {
        "label": label,
        "configured": all(cookies.get(key) for key in ("JSESSIONID", "SERVERNAME")),
    }
    if inquiry:
        data["profiles"] = identifiers(profile_ids(user))
    else:
        tables = user.get("tables", [])
        require(isinstance(tables, list))
        identifiers([table["profileId"] for table in tables])
        data["tables"] = [
            {
                "profileId": str(table["profileId"]),
                "name": field(table.get("name", ""), optional=True),
                "course_ids": identifiers(table.get("course_ids", [])),
            }
            for table in tables
        ]
    return data


def public_config(config):
    require(isinstance(config.get("USER_CONFIGS", []), list), "USER_CONFIGS 需为数组")
    require(isinstance(config.get("USE_PROXY", False), bool), "USE_PROXY 需为布尔值")
    for key in ("proxies", "INQUIRY_USER_DATA", "ENROLLMENT_DATA_API_PARAMS"):
        require(isinstance(config.get(key, {}), dict), f"{key} 需为表")
    accounts = [account_view(u) for u in config.get("USER_CONFIGS", [])]
    require(len({a["label"] for a in accounts}) == len(accounts), "账号名称不能重复")
    inquiry = config.get("INQUIRY_USER_DATA")
    term = config.get("ENROLLMENT_DATA_API_PARAMS", {})
    return {
        "accounts": accounts,
        "inquiry": account_view(inquiry, inquiry=True) if inquiry else None,
        "projectId": str(term.get("projectId", "")),
        "semesterId": str(term.get("semesterId", "")),
        "useProxy": config.get("USE_PROXY", False),
        "hasProxy": bool(config.get("proxies", {}).get("all")),
    }


def update_account(config, data, *, inquiry):
    previous = data.get("previous")
    if inquiry:
        user = config.setdefault("INQUIRY_USER_DATA", {})
        user["profileId"] = identifiers(data.get("profiles"))
    else:
        users = config.setdefault("USER_CONFIGS", [])
        if previous is None:
            user = {}
            users.append(user)
        else:
            user = get_user(config, previous)
        tables = data.get("tables")
        require(isinstance(tables, list) and tables, "请添加至少一张课表")
        existing = {str(t["profileId"]): t for t in user.get("tables", [])}
        updated = []
        for row in tables:
            require(isinstance(row, dict))
            pid = identifier(row.get("profileId"))
            table = existing.pop(pid, {"profileId": pid, "course_ids": []})
            name = field(row.get("name", ""), optional=True)
            if name:
                table["name"] = name
            else:
                table.pop("name", None)
            updated.append(table)
        require(
            data.get("confirmRemoval") is True or not any(t.get("course_ids") for t in existing.values()),
            "移除课表会删除其中的待选课程，请先确认",
        )
        user["tables"] = updated

    user["label"] = field(data.get("label"))
    cookies = user.setdefault("cookies", {})
    for key in ("JSESSIONID", "SERVERNAME"):
        value = field(data.get(key, ""), optional=True)
        if value:
            require(value.isascii() and not re.search(r'[\s;,"]', value), f"请只填写 {key} 的值")
            cookies[key] = value


def update_network(config, data):
    term = config.setdefault("ENROLLMENT_DATA_API_PARAMS", {})
    for key in ("projectId", "semesterId"):
        value = field(data.get(key), optional=True)
        term[key] = identifier(value) if value else ""
    enabled = data.get("useProxy")
    require(type(enabled) is bool)
    proxy = field(data.get("proxy", ""), optional=True)
    if proxy:
        config.setdefault("proxies", {})["all"] = proxy
    if enabled or proxy:
        address = config.get("proxies", {}).get("all", "")
        require(isinstance(address, str) and address, "请填写 SOCKS5 或 HTTP 代理地址和端口")
        try:
            url = urlsplit(address)
            require(
                url.scheme in {"socks5", "http"}
                and url.hostname
                and url.port
                and not any(c.isspace() for c in address)
                and not url.query
                and not url.fragment
                and url.path in ("", "/"),
                "请填写有效的 SOCKS5 或 HTTP 代理地址和端口",
            )
        except ValueError as exc:
            raise ConfigError("代理地址或端口无效") from exc
    config["USE_PROXY"] = enabled


def apply_edit(config, data):
    match data.get("action"):
        case "account" | "inquiry":
            update_account(config, data, inquiry=data["action"] == "inquiry")
        case "remove":
            label = field(data.get("label"))
            user = get_user(config, label)
            config["USER_CONFIGS"].remove(user)
        case "remove-inquiry":
            config.pop("INQUIRY_USER_DATA", None)
        case "network":
            update_network(config, data)
        case "plan":
            edits = data.get("edits")
            require(isinstance(edits, list) and edits, "没有待保存的修改")
            for edit in edits:
                require(isinstance(edit, dict))
                user = get_user(config, field(edit.get("label")))
                pid = identifier(edit.get("profileId"))
                table = next((t for t in user.get("tables", []) if str(t["profileId"]) == pid), None)
                require(table is not None, "找不到选课表")
                table["course_ids"] = identifiers(edit.get("course_ids"))
        case _:
            raise ConfigError("未知配置操作")


class Settings:
    def __init__(self, path, *, demo=False):
        self.path = path
        self.demo = demo

    def read(self, revision=None):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            require(not self.path.is_symlink(), "config.toml 指向的文件不存在")
            raw = b""
        except OSError as exc:
            raise ConfigError("无法读取 config.toml，请检查文件权限") from exc
        version = sha256(raw).hexdigest()
        if revision is not None and revision != version:
            raise StaleConfig("配置已在其他位置更改，请刷新页面后重试")
        try:
            config = tomllib.loads(raw.decode())
            require(
                self.demo or config.get("EAMS_ORIGIN", DEFAULT_ORIGIN) == DEFAULT_ORIGIN,
                "正式模式只允许学校教务地址",
            )
            view = public_config(config)
        except ConfigError as exc:
            raise ConfigError(f"请检查 config.toml。{exc}") from exc
        except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
            raise ConfigError("config.toml 格式有误，请检查文件。原文件已保留。") from exc
        return config, {**view, "revision": version, "demo": self.demo}

    def save(self, data):
        config, _ = self.read(field(data.get("revision")))
        apply_edit(config, data)
        public_config(config)
        try:
            write_config(self.path, config)
        except (OSError, ValueError, TypeError) as exc:
            raise ConfigError("保存失败，请检查 config.toml 的写入权限") from exc
        return self.read()[1]
