"""Shared selection scheduler. Each account owns its connection, queue and cooldown."""

import asyncio
from dataclasses import dataclass, field
from itertools import zip_longest

from config_loader import load_config
from eams import ACCOUNT_GAP, EamsError, Registrar

SUCCESS = {"selected", "already"}
PENDING = {"queued", "sending", "waiting", "retry"}
TRANSIENT = {"limited", "unavailable"}
MAX_TRANSIENT_ATTEMPTS = 3
OPEN_DELAY = 5.0


@dataclass
class Course:
    label: str
    profile: str
    course_id: str
    status: str = "queued"
    message: str = "Queued"
    attempts: int = 0
    receipts: list[str] = field(default_factory=list)
    ready_at: float = 0
    penalty: float = 1
    failures: int = 0

    def defer(self, queue, until):
        queue.remove(self)
        self.ready_at = until
        self.penalty = min(self.penalty * 1.2, max(1, len(queue)))
        queue.insert(int(self.penalty), self)


def interleave(user):
    tables = {}
    for table in user.get("tables", []):
        pid = table.get("profileId")
        if pid is None or not str(pid).strip():
            continue
        profile = str(pid).strip()
        if not isinstance(table.get("course_ids", []), list):
            raise ValueError("course_ids must be a list")
        courses = tables.setdefault(profile, {})
        for value in table.get("course_ids", []):
            course_id = str(value).strip()
            if course_id:
                courses[course_id] = Course(user.get("label", "Unknown"), profile, course_id)
    return [item for group in zip_longest(*(t.values() for t in tables.values())) for item in group if item]


class Selection:
    def __init__(self, config, users, *, endless=False):
        self.config = config
        self.plans = [(user, interleave(user)) for user in users]
        self.endless = endless
        self.stop = asyncio.Event()

    @property
    def courses(self):
        return [item for _, plan in self.plans for item in plan]

    def update(self, item, status, message, receipt=None):
        if receipt:
            item.receipts.append(receipt)
            del item.receipts[:-24]
        elif (item.status, item.message) == (status, message):
            return
        item.status, item.message = status, message
        self.on_change(item)

    async def wait(self, seconds):
        """Interrupt delays immediately, but allow an outstanding POST to finish."""
        if seconds > 0 and not self.stop.is_set():
            try:
                async with asyncio.timeout(seconds):
                    await self.stop.wait()
            except TimeoutError:
                pass
        return not self.stop.is_set()

    async def run(self, on_change):
        self.on_change = on_change
        async with asyncio.TaskGroup() as group:
            for user, plan in self.plans:
                if plan:
                    group.create_task(self.account(user, plan))

    async def account(self, user, plan):
        try:
            async with Registrar(self.config, user) as client:
                await self.process(client, plan.copy())
        except EamsError as exc:
            for item in plan:
                if item.status in PENDING:
                    self.update(item, exc.code, str(exc))
        finally:
            for item in plan:
                if item.status == "sending":
                    self.update(item, "unknown", "Request interrupted. Check the portal", "unknown")
                elif item.status in PENDING:
                    self.update(item, "stopped", "Stopped")

    async def process(self, client, queue):
        now = asyncio.get_running_loop().time
        entered = False
        active = set()
        transient = 0
        next_request = 0
        while queue:
            earliest = min(item.ready_at for item in queue)
            if not await self.wait(max(earliest, next_request) - now()):
                return
            ready = max(earliest, now())
            item = next(item for item in queue if item.ready_at <= ready)
            sending = False
            try:
                if not entered:
                    await client.enter()
                    entered = True
                if self.stop.is_set():
                    return
                if item.profile not in active:
                    await client.activate(item.profile)
                    active.add(item.profile)
                if self.stop.is_set():
                    return
                sending = True
                item.attempts += 1
                self.update(item, "sending", "Submitting")
                status, message = await client.select(item.profile, item.course_id)
            except EamsError as exc:
                code = exc.code
                receipt = code if sending else None
                if code == "unavailable" and sending:
                    item.failures += 1
                    delay = max(exc.retry_after, 2 ** min(item.failures - 1, 5))
                    next_request = now() + max(ACCOUNT_GAP, exc.retry_after)
                    if self.endless or item.failures < MAX_TRANSIENT_ATTEMPTS:
                        item.defer(queue, now() + delay)
                        self.update(item, "retry", f"{exc}. Retrying shortly", receipt)
                    else:
                        queue.remove(item)
                        self.update(item, code, str(exc), receipt)
                    continue
                if code in TRANSIENT:
                    # A server-directed pause applies to the entire account.
                    transient += 1
                    if not self.endless and transient >= MAX_TRANSIENT_ATTEMPTS:
                        self.update(item, code, str(exc), receipt)
                        raise
                    delay = max(exc.retry_after, 2 ** min(transient - 1, 5))
                    self.update(item, "retry", f"{exc}. Retrying in {delay:.0f} s", receipt)
                    next_request = now() + delay
                    continue
                transient = 0
                if code == "closed" or (not sending and entered and code == "rejected"):
                    # An unopened profile has no bearing on a course's priority.
                    waiting = code == "closed" and self.endless
                    active.discard(item.profile)
                    for peer in list(queue):
                        if not entered or peer.profile == item.profile:
                            self.update(
                                peer,
                                "waiting" if waiting else code,
                                str(exc),
                                receipt if peer is item else None,
                            )
                            if waiting:
                                peer.ready_at = now() + OPEN_DELAY
                            else:
                                queue.remove(peer)
                elif code == "full" and self.endless:
                    item.defer(queue, now() + min(30, 2 ** min(item.attempts, 5)))
                    self.update(item, "retry", "Course full. Waiting for a seat", receipt)
                else:
                    queue.remove(item)
                    self.update(item, code, str(exc), receipt)
                    if not sending or code in {"expired", "network", "tls", "proxy"}:
                        raise
            else:
                transient = 0
                queue.remove(item)
                self.update(item, status, message, status)
            next_request = now() + ACCOUNT_GAP


def print_update(item):
    prefix = f"User {item.label} ({item.profile}) - Course ID {item.course_id}:"
    if item.status == "sending":
        return
    if item.status == "selected":
        print(prefix, "Selection Succeeded!")
    elif item.status == "already":
        print(prefix, "Already selected.")
    elif item.status in PENDING or item.status == "unknown":
        print(prefix, item.message)
    else:
        print(prefix, f"Failed (reason: {item.message})")


async def main_select_courses(endless=False):
    config = load_config()
    try:
        selection = Selection(config, config.get("USER_CONFIGS", []), endless=endless)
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
