"""Shared selection scheduler. Each account owns its connection, queue and cooldown."""

import asyncio
from dataclasses import dataclass, field
from itertools import zip_longest

from shiep.config import ConfigError, eams_origin
from shiep.eams import ACCOUNT_GAP, EamsError, Registrar
from shiep.enrollments import Enrollments

SUCCESS = {"selected", "already", "recorded"}
PENDING = {"queued", "sending", "waiting", "retry"}
TRANSIENT = {"limited", "unavailable"}
MAX_TRANSIENT_ATTEMPTS = 3
OPEN_DELAY = 5.0


@dataclass
class Course:
    """One queue position, with a single active lesson at a time."""

    label: str
    profile: str
    choices: tuple[str, ...]
    recorded_id: str | None = None
    previous: list[tuple[int, str]] = field(default_factory=list)
    status: str = "queued"
    message: str = "Queued"
    attempts: int = 0
    receipts: list[str] = field(default_factory=list)
    ready_at: float = 0
    penalty: float = 1
    failures: int = 0

    @property
    def course_id(self):
        return self.recorded_id or self.choices[len(self.previous)]

    def advance(self, code):
        if code not in {"full", "conflict", "rejected"} or len(self.previous) + 1 == len(self.choices):
            return False
        # Keep the last attempt number and reason for every exhausted choice.
        self.previous.append((self.attempts, code))
        self.failures = 0
        return True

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
            choices = tuple(map(str, value)) if isinstance(value, list) else (str(value),)
            if not choices:
                raise ValueError("A fallback group cannot be empty")
            courses[choices[0]] = Course(user.get("label", "Unknown"), profile, choices)
    return [item for group in zip_longest(*(t.values() for t in tables.values())) for item in group if item]


class Selection:
    def __init__(self, config, users, *, endless=False, config_path=None):
        self.config = config
        self.enrollments = Enrollments(eams_origin(config), config_path)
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
            queue = [item for item in plan if not self.skip_recorded(item)]
            if not queue:
                return
            async with Registrar(self.config, user) as client:
                await self.process(client, queue)
        except ConfigError as exc:
            for item in plan:
                if item.status == "sending":
                    self.update(item, "unknown", str(exc), "unknown")
                elif item.status in PENDING:
                    self.update(item, "error", str(exc))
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

    def skip_recorded(self, item):
        records = self.enrollments.table(item.label, item.profile)
        for lesson in item.choices:
            outcome = records.get(lesson)
            if outcome == "unknown":
                item.recorded_id = lesson
                self.update(item, "unknown", "Earlier submission unconfirmed. Check the portal")
                return True
            if outcome == "enrolled" and len(item.choices) > 1:
                item.recorded_id = lesson
                self.update(item, "recorded", "Enrolled in an earlier run. Group skipped")
                return True
        return False

    async def submit(self, client, item):
        key = item.label, item.profile, item.course_id
        previous = self.enrollments.table(item.label, item.profile).get(item.course_id)
        # A process exit while awaiting the POST must leave an unconfirmed result.
        self.enrollments.record(*key, "unknown")
        item.attempts += 1
        self.update(item, "sending", "Submitting")
        try:
            result = await client.select(item.profile, item.course_id)
        except EamsError as exc:
            if exc.code != "unknown":
                self.enrollments.record(*key, previous)
            raise
        self.enrollments.record(*key, "enrolled")
        return result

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
                course_id = item.course_id
                status, message = await self.submit(client, item)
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
                if code == "closed" or (not sending and entered and code in {"error", "invalid"}):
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
                elif sending and code == "full" and self.endless:
                    attempts = item.attempts - (item.previous[-1][0] if item.previous else 0)
                    item.defer(queue, now() + min(30, 2 ** min(attempts, 5)))
                    self.update(item, "retry", "Course full. Waiting for a seat", receipt)
                elif sending and not self.stop.is_set() and item.advance(code):
                    self.update(item, "queued", f"{course_id}: {exc}. Trying {item.course_id} next", receipt)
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
