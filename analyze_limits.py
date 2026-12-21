import asyncio
import aiohttp
from aiohttp_socks import ProxyConnector
from config_loader import load_config
from config import eams_origin, request_headers

config = load_config()
INQUIRY_USER_DATA = config.get("INQUIRY_USER_DATA", {})
USE_PROXY = config.get("USE_PROXY", False)
proxies = config.get("proxies", {})
origin = eams_origin(config)
elect_url = f"{origin}/eams/stdElectCourse"
headers = request_headers(origin)

# URLs & Configuration
PID = INQUIRY_USER_DATA.get("profileId")[0] if isinstance(INQUIRY_USER_DATA.get("profileId"), list) else INQUIRY_USER_DATA.get("profileId")
URLS = {
    "ENTRY": f"{elect_url}.action",
    "DEFAULT": f"{elect_url}!defaultPage.action?electionProfile.id={PID}",
    "DATA": f"{elect_url}!data.action?profileId={PID}",
}


async def hit(session, url):
    """Single request, returns whether rate-limited"""
    try:
        async with session.get(url, headers=headers, cookies=INQUIRY_USER_DATA["cookies"], timeout=5) as resp:
            return "过快" in await resp.text() or resp.status == 503
    except Exception:
        return True


async def main():
    connector = ProxyConnector.from_url(proxies.get("all")) if USE_PROXY and proxies.get("all") else None
    async with aiohttp.ClientSession(connector=connector) as session:
        print(f"Testing ProfileID: {PID}\n")

        # --- Phase 1: Baselines ---
        baselines = {}
        for key, url in URLS.items():
            print(f"[Phase 1] Establishing baseline for {key}...")
            count = 0
            while count < 30:
                if await hit(session, url):
                    break
                count += 1
                await asyncio.sleep(0.1)
            baselines[key] = count
            print(f"  > {key} can take {count} hits alone.\n")
            await asyncio.sleep(5)  # Cooldown

        # --- Phase 2: Group Iteration ---
        print("[Phase 2] Testing FULL GROUP cycles (ENTRY -> DEFAULT -> DATA) repeatedly...")
        cycles = 0
        cycle_failed_at = None

        while cycles < 30:
            current_cycle = cycles + 1
            print(f"  Cycle {current_cycle:02d}: ", end="", flush=True)

            # Request each in this group sequentially
            for key, url in URLS.items():
                if await hit(session, url):
                    cycle_failed_at = key
                    break
                print(f"{key} ", end="", flush=True)

            if cycle_failed_at:
                print(f"-> 🚫 {cycle_failed_at} LIMITED")
                break

            print("-> ✅ OK")
            cycles += 1
            # await asyncio.sleep(0.2)  # Simulate real operation interval

        # --- Analysis ---
        print("\n" + "=" * 55)
        print("ANALYSIS COMPLETE")
        print(f"  Min individual baseline: {min(baselines.values())} hits")
        print(f"  Total successful cycles: {cycles}")

        # Core logic judgement
        # If total cycles * 3 approaches or equals max single-endpoint threshold, indicates global sharing
        if cycle_failed_at:
            print(f"  Failed at: {cycle_failed_at}")

        print("-" * 55)
        if cycles < min(baselines.values()):
            print("  Conclusion: SHARED POOL DETECTED")
            print("  The entire sequence consumes a global session quota.")
            print("  STRATEGY: Minimize requests in utils.py (KEEP COMMENTED).")
        else:
            print("  Conclusion: NO GLOBAL POOL INTERFERENCE")
            print("  APIs are likely independent or the pool is large enough.")
            print("  STRATEGY: Safe to use, but keep data.action commented to save quota.")
        print("=" * 55)


if __name__ == "__main__":
    asyncio.run(main())
