"""Terminal commands for a read-only course plan."""

import csv
import tomllib
from pathlib import Path

from tqdm.asyncio import tqdm

from shiep.config import ConfigError, lesson_ids, parse_config
from shiep.course_data import filter_courses
from shiep.eams import EamsError, catalog, fetch_enrollments, validate_account
from shiep.selection import PENDING, SUCCESS, Selection

CONFIG_PATH = Path("config.toml")


def load_config() -> dict:
    """Load config.toml, return empty config on error"""
    if not CONFIG_PATH.exists():
        print("Error: config.toml not found.")
        print("  Copy config.toml.example to config.toml and fill in your credentials.")
        return _empty_config()

    try:
        return parse_config(CONFIG_PATH.read_bytes())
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


async def validate():
    config = load_config()
    users = config.get("USER_CONFIGS", [])
    if not users:
        print("Cannot find any cookies.")
        return
    results = await tqdm.gather(
        *(validate_account(config, user) for user in users), desc="Checking accounts", disable=None
    )
    for user, result in zip(users, results):
        print(f"[{result['status']}] {user.get('label', 'Unknown')}: {result['message']}")

    valid = sum(row["status"] == "valid" for row in results)
    invalid = sum(row["status"] in ("expired", "missing") for row in results)
    print("\n--- Cookie Verification Summary ---")
    print(f"Total verified: {len(results)}")
    print(f"Valid cookies: {valid}")
    print(f"Invalid cookies: {invalid}")
    print(f"Unable to verify: {len(results) - valid - invalid}")


async def check():
    config = load_config()
    print("Fetching enrollment data...")
    try:
        enrollments = await fetch_enrollments(config)
    except EamsError as exc:
        print(f"Could not fetch enrollment data: {exc}")
        return

    totals = {"Available": 0, "Unavailable": 0, "Unknown": 0}
    for user in config.get("USER_CONFIGS", []):
        for table in user.get("tables", []):
            for course_id in lesson_ids(table.get("course_ids", [])):
                seats = enrollments.get(str(course_id))
                if seats is None or None in seats.values():
                    status = "Unknown"
                elif seats["enrolled"] < seats["limit"]:
                    status = "Available"
                else:
                    status = "Unavailable"
                totals[status] += 1
                print(
                    f"[{status}] User: {user.get('label')} Table: {table.get('profileId')} Course: {course_id}"
                )
    print("\n--- Courses Checking Summary ---")
    print(f"Total checked: {sum(totals.values())}")
    print(f"available courses: {totals['Available']}")
    print(f"Unavailable courses: {totals['Unavailable']}")
    print(f"Unknown courses: {totals['Unknown']}")


def export_csv(courses):
    path = input("Enter the file path to save the CSV: ").strip()
    if not path.endswith(".csv"):
        path += ".csv"
    path = Path(path).absolute()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8-sig") as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=sorted(courses[0]))
            writer.writeheader()
            writer.writerows(courses)
        print(f"Successfully exported {len(courses)} filtered courses to {path}\n")
    except OSError as exc:
        print(f"Error writing to file {path}: {exc}\n")


def course_sort_key(course):
    try:
        credits = float(course["credits"])
    except (TypeError, ValueError):
        credits = 0
    return course["type"], -credits, course["id"]


async def inquire():
    config = load_config()
    user = choose_catalog_account(config)
    if user is None:
        return
    print(f"Fetching courses for {user['label']}...")
    try:
        result = await catalog(config, user)
    except EamsError as exc:
        print(f"Could not fetch course data: {exc}")
        return
    for warning in result["warnings"]:
        print(warning)
    if term := result["term"]:
        print(f"Detected project ID: {term['projectId']}, semester ID: {term['semesterId']}")
    courses = [
        dict(row, profileId=pid, **result["counts"].get(row["id"], {"enrolled": None, "limit": None}))
        for pid, rows in result["tables"].items()
        for row in rows
    ]
    if not courses:
        print("No courses found.")
        return

    print("\n--- Course Inquiry Ready ---")
    while True:
        keyword = input(
            "\nInput course name keyword or 'key=value' to search by field ('q' to quit): "
        ).strip()
        if keyword.lower() == "q":
            break
        filtered = sorted(filter_courses(courses, keyword), key=course_sort_key)
        if not filtered:
            print("No matching course found.")
            continue
        for item in filtered:
            row = {k: v if v is not None else "N/A" for k, v in item.items()}
            print(
                f"Table: {row['profileId']}, ID: {row['id']}, No: {row['no']}, Type: {row['type']}, "
                f"Credits: {row['credits']}, Enrolled: {row['enrolled']}/{row['limit']}, "
                f"Name: {row['name']}, Teacher: {row['teacher']}"
            )
        print(f"{len(filtered)} matching courses in total.\n")

        if (
            input("Do you want to export the filtered courses to a CSV file? (y/n): ").strip().lower()
            == "y"
        ):
            export_csv(filtered)
    print("--- Course Inquiry Ended ---")


def print_update(item):
    prefix = f"User {item.label} ({item.profile}) - Course ID"
    if item.status == "sending":
        return
    if item.status == "queued":
        print(prefix, item.message)
        return
    prefix += f" {item.course_id}:"
    if item.status == "selected":
        print(prefix, "Selection Succeeded!")
    elif item.status == "already":
        print(prefix, "Already selected.")
    elif item.status in PENDING or item.status in {"unknown", "recorded"}:
        print(prefix, item.message)
    else:
        print(prefix, f"Failed (reason: {item.message})")


async def start(endless=False):
    config = load_config()
    try:
        selection = Selection(config, config.get("USER_CONFIGS", []), endless=endless, config_path=CONFIG_PATH)
    except ConfigError as exc:
        print(exc)
        return
    except ValueError as exc:
        print(f"Invalid config.toml: {exc}")
        return
    if not selection.courses:
        print("No courses configured. Check USER_CONFIGS in config.toml.")
        return
    print(f"Starting selection for {len(selection.courses)} course(s)...")
    await selection.run(print_update)
    failed = [item for item in selection.courses if item.status not in SUCCESS]
    if failed:
        print("\nSummary of failed or unconfirmed course selections:")
        for item in failed:
            print(f"User {item.label} ({item.profile}) - Course ID {item.course_id}: {item.message}")
    else:
        print("\nNo failed course selections.")
