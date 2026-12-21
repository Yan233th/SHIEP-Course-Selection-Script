from config_loader import load_config
from course_data import counts
from eams import EamsError, Registrar, inquiry_account


async def check_course():
    config = load_config()
    print("Fetching enrollment data...")
    try:
        async with Registrar(config, inquiry_account(config)) as client:
            enrollments = await client.enrollments()
    except EamsError as exc:
        print(f"Could not fetch enrollment data: {exc}")
        return

    totals = {"Available": 0, "Unavailable": 0, "Unknown": 0}
    for user in config.get("USER_CONFIGS", []):
        for table in user.get("tables", []):
            for course_id in table.get("course_ids", []):
                seats = counts(enrollments, course_id)
                if None in seats.values():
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
