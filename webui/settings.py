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


def get_user(config, label):
    if label is None and config.get("INQUIRY_USER_DATA"):
        return config["INQUIRY_USER_DATA"]
    for user in config.get("USER_CONFIGS", []):
        if user["label"] == label:
            return user
    raise ConfigError("Account not found")


def account_view(user, *, inquiry=False):
    require(isinstance(user, dict))
    cookies = user.get("cookies", {})
    require(
        isinstance(cookies, dict) and all(isinstance(v, str) for v in cookies.values()),
        "Cookie values must be strings",
    )
    label = user.get("label", "Inquiry account" if inquiry else "")
    require(field(label) == label, "Remove leading or trailing spaces from the account name")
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
    require(isinstance(config.get("USER_CONFIGS", []), list), "USER_CONFIGS must be an array")
    require(isinstance(config.get("USE_PROXY", False), bool), "USE_PROXY must be a boolean")
    for key in ("proxies", "INQUIRY_USER_DATA", "ENROLLMENT_DATA_API_PARAMS"):
        require(isinstance(config.get(key, {}), dict), f"{key} must be a table")
    accounts = [account_view(u) for u in config.get("USER_CONFIGS", [])]
    require(len({a["label"] for a in accounts}) == len(accounts), "Account names must be unique")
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
        require(isinstance(tables, list) and tables, "Add at least one course table")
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
            "Confirm removal of the table and its planned courses",
        )
        user["tables"] = updated

    user["label"] = field(data.get("label"))
    cookies = user.setdefault("cookies", {})
    for key in ("JSESSIONID", "SERVERNAME"):
        value = field(data.get(key, ""), optional=True)
        if value:
            require(value.isascii() and not re.search(r'[\s;,"]', value), f"Enter only the value of {key}")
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
        require(isinstance(address, str) and address, "Enter a SOCKS5 or HTTP proxy address and port")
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
                "Enter a valid SOCKS5 or HTTP proxy address and port",
            )
        except ValueError as exc:
            raise ConfigError("Invalid proxy address or port") from exc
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
            require(isinstance(edits, list) and edits, "No changes to save")
            for edit in edits:
                require(isinstance(edit, dict))
                user = get_user(config, field(edit.get("label")))
                pid = identifier(edit.get("profileId"))
                table = next((t for t in user.get("tables", []) if str(t["profileId"]) == pid), None)
                require(table is not None, "Course table not found")
                table["course_ids"] = identifiers(edit.get("course_ids"))
        case _:
            raise ConfigError("Unknown configuration action")


class Settings:
    def __init__(self, path, *, demo=False):
        self.path = path
        self.demo = demo

    def read(self, revision=None):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            require(not self.path.is_symlink(), "The config.toml link points to a missing file")
            raw = b""
        except OSError as exc:
            raise ConfigError("Cannot read config.toml. Check file permissions") from exc
        version = sha256(raw).hexdigest()
        if revision is not None and revision != version:
            raise StaleConfig("Settings changed elsewhere. Reload the page and try again")
        try:
            config = tomllib.loads(raw.decode())
            require(
                self.demo or config.get("EAMS_ORIGIN", DEFAULT_ORIGIN) == DEFAULT_ORIGIN,
                "Live mode requires the university registrar URL",
            )
            view = public_config(config)
        except ConfigError as exc:
            raise ConfigError(f"Check config.toml. {exc}") from exc
        except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
            raise ConfigError("Invalid config.toml. The original file is unchanged") from exc
        return config, {**view, "revision": version, "demo": self.demo}

    def save(self, data):
        config, _ = self.read(field(data.get("revision")))
        apply_edit(config, data)
        public_config(config)
        try:
            write_config(self.path, config)
        except (OSError, ValueError, TypeError) as exc:
            raise ConfigError("Save failed. Check write permissions for config.toml") from exc
        return self.read()[1]
