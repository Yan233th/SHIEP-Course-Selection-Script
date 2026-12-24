import asyncio
import csv
from pathlib import Path

from config_loader import add_courses_directly, choose_catalog_account, load_config
from course_data import filter_courses
from eams import EamsError, catalog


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


async def inquire_course_info():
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
        if input("Do you want to add any course to config.toml? (y/n): ").strip().lower() == "y":
            matches = {}
            for row in filtered:
                matches.setdefault((user["label"], row["profileId"]), set()).add(row["id"])
            add_courses_directly(matches)
    print("--- Course Inquiry Ended ---")


if __name__ == "__main__":
    asyncio.run(inquire_course_info())
