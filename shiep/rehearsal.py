"""Check a plan against the registrar, then run its queue entirely offline."""

from random import random

from shiep.course_data import course_info
from shiep.eams import EamsError, Registrar
from shiep.selection import Selection


class Rehearsal(Selection):
    async def run_plan(self, user, plan):
        async with Registrar(self.config, user) as client:
            await self.prepare(client, plan)
        await self.process(plan, self.simulate, action="Rehearsing")

    async def open_page(self, client, items, profile=None):
        """Check each page once, even before enrollment opens."""
        if profile is None:
            await client.enter()
            return
        await client.activate(profile)
        if self.stop.is_set():
            return
        available = {str(row["id"]): row for row in await client.lessons(profile)}
        for item in items:
            item.lessons = [
                course_info(available[cid]) if cid in available else {**course_info({"id": cid}), "missing": True}
                for cid in item.choices
            ]
            missing = [lesson["id"] for lesson in item.lessons if lesson.get("missing")]
            if missing:
                self.update(item, "invalid", "Not listed in this table: " + ", ".join(missing))
            else:
                self.update(item, "queued", "Access and course IDs verified")

    async def simulate(self, item):
        # Exercise retries and fallbacks without making a valid plan look misconfigured.
        outcome = random()
        if outcome < 0.2 and len(item.previous) + 1 < len(item.choices):
            raise EamsError("conflict", "Simulated conflict")
        if outcome < 0.5 and not item.full_attempts and self.max_attempts > 1:
            raise EamsError("full", "Simulated full course")
        return "verified", "Checks passed. Simulated success"
