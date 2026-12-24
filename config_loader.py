import os
import tomllib
from pathlib import Path
from tempfile import NamedTemporaryFile

import tomli_w

from config import validate_config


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


def load_config() -> dict:
    """Load config.toml, return empty config on error"""
    config_path = Path("config.toml")

    if not config_path.exists():
        print("Error: config.toml not found.")
        print("  Copy config.toml.example to config.toml and fill in your credentials.")
        return _empty_config()

    try:
        return parse_config(config_path.read_bytes())
    except tomllib.TOMLDecodeError as e:
        print(f"Error: config.toml is not valid TOML: {e}")
        return _empty_config()
    except Exception as e:
        print(f"Error loading config.toml: {e}")
        return _empty_config()


def _empty_config() -> dict:
    """Return empty config structure to prevent crashes"""
    return {
        "USE_PROXY": False,
        "proxies": {},
        "USER_CONFIGS": [],
        "INQUIRY": {},
    }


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


def choose_catalog_account(config):
    users = [user for user in config.get("USER_CONFIGS", []) if user.get("tables")]
    if not users:
        print("Add an account with at least one table to config.toml.")
        return None
    if len(users) == 1:
        return users[0]
    for index, user in enumerate(users, 1):
        print(f"  [{index}] {user['label']}")
    choice = input("Choose an account to load courses [number]: ").strip()
    if choice.isdecimal() and 1 <= int(choice) <= len(users):
        return users[int(choice) - 1]
    print("Invalid account selection.")
    return None
