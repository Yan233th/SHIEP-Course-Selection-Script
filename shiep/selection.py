"""Shared selection scheduler. Each account owns its connection and queue."""

import asyncio
from dataclasses import dataclass, field
from itertools import zip_longest
from math import inf

from shiep.config import DEFAULT_MAX_ATTEMPTS
from shiep.eams import ACCOUNT_GAP, EamsError, Registrar

SUCCESS = {"selected", "already"}
PENDING = {"queued", "sending", "waiting", "retry"}
ACCOUNT_ERRORS = {"expired", "missing", "tls", "proxy"}


def request_delay(exc, backoff):
    """Only consecutive rate limits extend the account gap beyond Retry-After."""
    backoff = min(32, max(1, backoff * 2)) if exc.code == "limited" else 0
    return max(ACCOUNT_GAP, exc.retry_after, backoff), backoff


@dataclass
class Course:
    """One queue position, with a single active lesson at a time."""

    label: str
    profile: str
    choices: tuple[str, ...]
    previous: list[tuple[int, str]] = field(default_factory=list)
    status: str = "queued"
    message: str = "Queued"
    attempts: int = 0
    receipts: list[str] = field(default_factory=list)
    penalty: float = 1
    full_attempts: int = 0
    errors: int = 0
    lessons: list[dict] | None = None

    @property
    def course_id(self):
        return self.choices[len(self.previous)]

    def advance(self, code):
        if code not in {"full", "conflict", "rejected"} or len(self.previous) + 1 == len(self.choices):
            return False
        # Keep the last attempt number and reason for every exhausted choice.
        self.previous.append((self.attempts, code))
        self.penalty = 1
        self.full_attempts = self.errors = 0
        return True

    def retry(self, exc, limit):
        if exc.code == "full":
            self.full_attempts += 1
            return self.full_attempts < limit
        if exc.transient or exc.code == "error":
            self.errors += 1
            return self.errors < limit
        return False

    def defer(self, queue):
        queue.remove(self)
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
    def __init__(self, config, users, *, endless=False):
        self.config = config
        self.plans = [(user, interleave(user)) for user in users]
        self.max_attempts = inf if endless else config.get("MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS)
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
            await self.run_plan(user, plan)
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

    async def run_plan(self, user, plan):
        async with Registrar(self.config, user) as client:
            await self.prepare(client, plan)
            await self.process(plan, lambda item: client.select(item.profile, item.course_id))

    async def open_page(self, client, items, profile=None):
        """Retry a prerequisite in place, independently of any lesson's attempts."""
        errors = backoff = 0
        while not self.stop.is_set():
            try:
                if profile is None:
                    await client.enter()
                else:
                    await client.activate(profile)
            except EamsError as exc:
                if exc.code == "closed":
                    status = "waiting"
                elif exc.transient:
                    errors += 1
                    if errors >= self.max_attempts:
                        raise
                    status = "retry"
                else:
                    raise
                for item in items:
                    self.update(item, status, str(exc))
                delay, backoff = request_delay(exc, backoff)
                await self.wait(delay)
            else:
                for item in items:
                    self.update(item, "queued", "Queued")
                return

    async def prepare(self, client, plan):
        await self.open_page(client, plan)
        tables = {}
        for item in plan:
            tables.setdefault(item.profile, []).append(item)
        for profile, items in tables.items():
            if self.stop.is_set():
                return
            delay = ACCOUNT_GAP if len(tables) > 1 else 0
            try:
                await self.open_page(client, items, profile)
            except EamsError as exc:
                if exc.code in ACCOUNT_ERRORS:
                    raise
                for item in items:
                    self.update(item, exc.code, str(exc))
                if not any(peer.status == "queued" for peer in plan):
                    return
                delay = max(delay, exc.retry_after)
            if delay and not await self.wait(delay):
                return

    async def process(self, plan, submit, *, action="Submitting"):
        queue = [item for item in plan if item.status == "queued"]
        backoff = 0
        while queue and not self.stop.is_set():
            item = queue[0]
            course_id = item.course_id
            item.attempts += 1
            self.update(item, "sending", action)
            try:
                status, message = await submit(item)
            except EamsError as exc:
                code = exc.code
                delay, backoff = request_delay(exc, backoff)
                if code == "closed":
                    self.update(item, "waiting", str(exc), code)
                elif item.retry(exc, self.max_attempts):
                    item.defer(queue)
                    self.update(item, "retry", f"{exc}. Retrying", code)
                elif not self.stop.is_set() and item.advance(code):
                    self.update(item, "queued", f"{course_id}: {exc}. Trying {item.course_id} next", code)
                else:
                    queue.pop(0)
                    self.update(item, code, str(exc), code)
                    if code in ACCOUNT_ERRORS:
                        raise
            else:
                delay, backoff = ACCOUNT_GAP, 0
                queue.pop(0)
                self.update(item, status, message, status)
            if queue and not await self.wait(delay):
                return
