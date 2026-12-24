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


def _save_config(path: Path, config_data: dict) -> bool:
    try:
        validate_config(config_data)
        write_config(path, config_data)
    except Exception as e:
        print(f"Error writing config.toml: {e}")
        return False
    return True


def add_course_to_config(label: str, profile_id: str, course_id: str) -> bool:
    """
    Add a course ID to the specified user's config.toml configuration.

    Args:
        label: User label (label in USER_CONFIGS)
        profile_id: Course table ID (profileId in tables)
        course_id: Course ID (to be added to course_ids list)

    Returns:
        True if added successfully, False if failed (not found or already exists)
    """
    config_path = Path("config.toml")
    if not config_path.exists():
        print("Error: config.toml not found.")
        return False

    # Read current config
    try:
        config_data = parse_config(config_path.read_bytes())
    except Exception as e:
        print(f"Error reading config.toml: {e}")
        return False

    # Find corresponding user config
    user_config = None
    for user in config_data.get("USER_CONFIGS", []):
        if user.get("label") == label:
            user_config = user
            break

    if not user_config:
        print(f"Error: User '{label}' not found in config.toml")
        return False

    # Find corresponding table (profileId match)
    target_table = None
    for table in user_config.get("tables", []):
        if str(table.get("profileId")) == str(profile_id):
            target_table = table
            break

    if not target_table:
        print(f"Error: Table with profileId '{profile_id}' not found for user '{label}'")
        return False

    # Check if course ID already exists
    course_ids = target_table.get("course_ids", [])
    if course_id in [str(cid) for cid in course_ids]:
        print(f"Course ID {course_id} already exists in user '{label}', table '{profile_id}'")
        return False

    # Add course ID
    course_ids.append(course_id)
    target_table["course_ids"] = course_ids

    if not _save_config(config_path, config_data):
        return False
    print(f"✓ Successfully added course {course_id} to user '{label}', table '{profile_id}'")
    return True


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


def list_user_configs() -> list[dict]:
    """
    List all users and their tables in USER_CONFIGS for interactive selection.
    Re-reads config.toml each time to reflect latest changes.

    Returns:
        [{"label": "User_Alice", "tables": [{"profileId": "114514"}, ...]}, ...]
    """
    # Re-read config to get latest data (important for interactive sessions)
    fresh_config = load_config()
    user_configs = fresh_config.get("USER_CONFIGS", [])
    return [
        {
            "label": user.get("label", "Unknown"),
            "tables": [
                {"profileId": str(table.get("profileId", ""))}
                for table in user.get("tables", [])
            ]
        }
        for user in user_configs
    ]


def create_user_config(label: str, profile_id: str, jsessionid: str, servername: str) -> bool:
    """
    Create a new user configuration or add a new table to existing user.

    If user label does not exist: create new user with one table
    If user label exists: add new table to that user (reuse existing cookies)

    Args:
        label: User label (e.g., "User_Alice")
        profile_id: Course table ID
        jsessionid: JSESSIONID cookie value
        servername: SERVERNAME cookie value

    Returns:
        True if created/added successfully, False otherwise
    """
    config_path = Path("config.toml")
    if not config_path.exists():
        print("Error: config.toml not found.")
        return False

    # Read current config
    try:
        config_data = parse_config(config_path.read_bytes())
    except Exception as e:
        print(f"Error reading config.toml: {e}")
        return False

    # Check if user label already exists
    existing_user = None
    for user in config_data.get("USER_CONFIGS", []):
        if user.get("label") == label:
            existing_user = user
            break

    if existing_user:
        # User exists: check if profileId already exists
        for table in existing_user.get("tables", []):
            if str(table.get("profileId")) == str(profile_id):
                print(f"Error: Table with profileId '{profile_id}' already exists for user '{label}'")
                return False

        # Add new table to existing user
        new_table = {
            "profileId": profile_id,
            "course_ids": []
        }
        existing_user.setdefault("tables", []).append(new_table)
        message = f"✓ Successfully added table '{profile_id}' to existing user '{label}'"
    else:
        # Create new user
        new_user = {
            "label": label,
            "tables": [
                {
                    "profileId": profile_id,
                    "course_ids": []
                }
            ],
            "cookies": {
                "JSESSIONID": jsessionid,
                "SERVERNAME": servername
            }
        }

        if "USER_CONFIGS" not in config_data:
            config_data["USER_CONFIGS"] = []
        config_data["USER_CONFIGS"].append(new_user)
        message = f"✓ Successfully created user '{label}' with profileId '{profile_id}'"

    if not _save_config(config_path, config_data):
        return False
    print(message)
    return True


def add_courses_directly(matches: dict[tuple[str, str], set[str]] | None = None):
    """Add known IDs freely, or restrict catalog results to their original account and table."""
    print("--- Add Courses to Config ---")

    # List available user configurations
    users = list_user_configs()

    targets = [(u["label"], t["profileId"]) for u in users for t in u["tables"]]
    if matches is not None:
        targets = [target for target in targets if target in matches]
        if not targets:
            print("The matching tables are no longer configured.")
            return

    # User selects target config or creates new
    try:
        if matches is not None and len(targets) == 1:
            choice_idx = 1
        else:
            if matches is None:
                print("  [0] Create a user or add a table")
            for index, (label, pid) in enumerate(targets, 1):
                print(f"  [{index}] {label} - profileId: {pid}")
            choice_idx = int(input("\nSelect a course table [number]: ").strip())

        if choice_idx == 0 and matches is None:
            # Create new user or add table to existing user
            print("\n--- Create New User / Add Table ---")
            label = input("Enter user label (e.g., User_Alice): ").strip()
            if not label:
                print("Error: User label cannot be empty")
                return

            # Check if user already exists
            user_exists = any(u["label"] == label for u in users)

            profile_id = input("Enter profileId: ").strip()
            if not profile_id:
                print("Error: profileId cannot be empty")
                return

            if user_exists:
                # User exists, add new table (no need for cookies)
                print(f"User '{label}' exists, adding new table (using existing cookies)...")
                if not create_user_config(label, profile_id, "", ""):
                    print("Failed to add table")
                    return
            else:
                # New user, need cookies
                jsessionid = input("Enter JSESSIONID cookie: ").strip()
                if not jsessionid:
                    print("Error: JSESSIONID cannot be empty")
                    return

                servername = input("Enter SERVERNAME cookie: ").strip()
                if not servername:
                    print("Error: SERVERNAME cannot be empty")
                    return

                if not create_user_config(label, profile_id, jsessionid, servername):
                    print("Failed to create user config")
                    return

            selected_label = label
            selected_profile_id = profile_id

        elif 1 <= choice_idx <= len(targets):
            selected_label, selected_profile_id = targets[choice_idx - 1]
            print(f"Selected: {selected_label} - profileId: {selected_profile_id}")

        else:
            print("Invalid selection")
            return

        allowed_ids = matches[selected_label, selected_profile_id] if matches is not None else None
        while True:
            course_ids_input = input("\nEnter course ID(s) to add (space/comma separated, or 'q' to cancel): ").strip()

            if course_ids_input.lower() == 'q':
                print("Add operation cancelled")
                return

            # Parse multiple IDs (support space and comma separation)
            course_ids = [cid.strip() for cid in course_ids_input.replace(',', ' ').split() if cid.strip()]

            if not course_ids:
                print("No course ID entered, please try again")
                continue

            if allowed_ids is not None:
                missing = [cid for cid in course_ids if cid not in allowed_ids]
                if missing:
                    print(f"Course ID(s) not in this table's results: {', '.join(missing)}")
                    continue

            success_count = 0
            for cid in course_ids:
                if add_course_to_config(selected_label, selected_profile_id, cid):
                    success_count += 1

            print(f"✓ Successfully added {success_count}/{len(course_ids)} course(s)")
            break  # Exit retry loop

    except ValueError:
        print("Invalid input")
    except KeyboardInterrupt:
        print("\nAdd operation cancelled")

    print("--- Add Courses Ended ---")
