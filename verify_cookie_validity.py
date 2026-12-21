from tqdm.asyncio import tqdm

from config_loader import load_config
from eams import validate_account


async def verify_cookie_validity():
    config = load_config()
    users = list(config.get("USER_CONFIGS", []))
    if config.get("INQUIRY_USER_DATA"):
        users.append(config["INQUIRY_USER_DATA"])
    if not users:
        print("Cannot find any cookies.")
        return
    results = await tqdm.gather(
        *(validate_account(config, user) for user in users), desc="Checking accounts", disable=None
    )
    for user, result in zip(users, results):
        print(f"[{result['status']}] {user.get('label', 'Inquiry')}: {result['message']}")

    valid = sum(row["status"] == "valid" for row in results)
    invalid = sum(row["status"] in ("expired", "missing") for row in results)
    print("\n--- Cookie Verification Summary ---")
    print(f"Total verified: {len(results)}")
    print(f"Valid cookies: {valid}")
    print(f"Invalid cookies: {invalid}")
    print(f"Unable to verify: {len(results) - valid - invalid}")
