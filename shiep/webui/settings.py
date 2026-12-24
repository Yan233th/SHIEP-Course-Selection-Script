"""Read the shared TOML, exposing editable fields and write-only credentials to the web UI."""

from hashlib import sha256
from urllib.parse import urlsplit

from shiep.config import (
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_PROJECT_ID,
    ConfigError,
    cookie_value,
    course_plan,
    eams_origin,
    field,
    identifier,
    inquiry_settings,
    parse_config,
    require,
    validate_config,
    write_config,
)


class StaleConfig(ConfigError):
    pass


def get_user(config, label):
    for user in config.get("USER_CONFIGS", []):
        if user["label"] == label:
            return user
    raise ConfigError("Account not found")


def account_view(user):
    cookies = user.get("cookies", {})
    return {
        "label": user["label"],
        "configured": all(cookies.get(key) for key in ("JSESSIONID", "SERVERNAME")),
        "tables": [
            {
                "profileId": str(table["profileId"]),
                "name": table.get("name", "").strip(),
                "course_ids": course_plan(table.get("course_ids", [])),
            }
            for table in user.get("tables", [])
        ],
    }


def proxy_address(config):
    if not config.get("USE_PROXY"):
        return ""
    url = urlsplit(config.get("proxies", {}).get("all", ""))
    # Keep the host and port (including IPv6 brackets), never the login.
    return f"{url.scheme}://{url.netloc.rpartition('@')[2]}" if url.netloc else ""


def public_config(config):
    return {
        "origin": eams_origin(config),
        "maxAttempts": config.get("MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS),
        "hasCookies": any(u.get("cookies") for u in config.get("USER_CONFIGS", [])),
        "accounts": [account_view(u) for u in config.get("USER_CONFIGS", [])],
        "inquiry": inquiry_settings(config),
        "proxy": proxy_address(config),
    }


def account_cookies(user, data):
    cookies = user.get("cookies", {}).copy()
    for key in ("JSESSIONID", "SERVERNAME"):
        value = cookie_value(key, data.get(key, ""))
        if value:
            cookies[key] = value
    return cookies


def update_account(config, data):
    previous = data.get("previous")
    users = config.setdefault("USER_CONFIGS", [])
    if previous is None:
        user = {}
        users.append(user)
    else:
        user = get_user(config, previous)
    tables = data.get("tables")
    require(isinstance(tables, list), "Expected a list of course tables")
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
    if previous is not None and config.get("INQUIRY", {}).get("account") == previous:
        config["INQUIRY"]["account"] = user["label"]
    user["cookies"] = account_cookies(user, data)


def update_inquiry(config, data):
    account = field(data.get("account"), optional=True)
    if account:
        get_user(config, account)
    inquiry = config.setdefault("INQUIRY", {})
    inquiry["account"] = account
    inquiry["projectId"] = identifier(field(data.get("projectId", ""), optional=True) or DEFAULT_PROJECT_ID)
    semester = field(data.get("semesterId"), optional=not account)
    inquiry["semesterId"] = identifier(semester) if semester else ""


def update_network(config, data):
    if "origin" in data:
        origin = eams_origin({"EAMS_ORIGIN": data["origin"]})
        if origin != eams_origin(config):
            for user in config.get("USER_CONFIGS", []):
                if user.get("cookies"):
                    require(data.get("clearCookies") is True, "Confirm clearing cookies before changing server")
                    del user["cookies"]
            config["EAMS_ORIGIN"] = origin
    proxy = field(data.get("proxy"), optional=True)
    if proxy:
        try:
            url = urlsplit(proxy)
            require(
                url.scheme in {"socks5", "socks5h", "http"}
                and url.hostname
                and url.port
                and not any(c.isspace() for c in proxy)
                and not url.query
                and not url.fragment
                and url.path in ("", "/"),
                "Enter a valid socks5://, socks5h:// or http:// proxy address and port",
            )
        except ValueError as exc:
            raise ConfigError("Invalid proxy address or port") from exc
    # Saving an unchanged address must preserve any credentials in the file.
    if proxy != proxy_address(config):
        config.setdefault("proxies", {})["all"] = proxy
    config["USE_PROXY"] = bool(proxy)


def apply_edit(config, data):
    match data.get("action"):
        case "account":
            update_account(config, data)
        case "inquiry":
            update_inquiry(config, data)
        case "enrollment":
            config["MAX_ATTEMPTS"] = data.get("maxAttempts")
        case "remove":
            label = field(data.get("label"))
            user = get_user(config, label)
            config["USER_CONFIGS"].remove(user)
            if config.get("INQUIRY", {}).get("account") == label:
                config["INQUIRY"].pop("account")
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
                table["course_ids"] = course_plan(edit.get("course_ids"))
        case _:
            raise ConfigError("Unknown configuration action")


class Settings:
    def __init__(self, path):
        self.path = path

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
            config = parse_config(raw)
            view = public_config(config)
        except ConfigError as exc:
            raise ConfigError(f"Check config.toml. {exc}") from exc
        except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
            raise ConfigError("Invalid config.toml. The original file is unchanged") from exc
        return config, {**view, "revision": version}

    def save(self, data):
        config, _ = self.read(field(data.get("revision")))
        apply_edit(config, data)
        validate_config(config)
        try:
            write_config(self.path, config)
        except (OSError, ValueError, TypeError) as exc:
            raise ConfigError("Save failed. Check write permissions for config.toml") from exc
        return self.read()[1]
