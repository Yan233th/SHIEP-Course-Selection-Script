import asyncio
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from shiep.eams import EamsError, Registrar
from shiep.rehearsal import Rehearsal
from simulator.server import BASE, make_target, sample_config


class RehearsalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []

        @web.middleware
        async def record(request, handler):
            self.requests.append((request.method, request.path, dict(request.query)))
            return await handler(request)

        app = make_target(opens_in=60)
        app.middlewares.insert(0, record)
        server = await self.enterAsyncContext(TestServer(app))
        self.config = sample_config(str(server.make_url("/")).rstrip("/"))
        self.user, self.other = self.config["USER_CONFIGS"]
        self.general, self.major = self.user["tables"]
        self.enterContext(patch("shiep.selection.ACCOUNT_GAP", 0))

    async def test_only_reads_used_tables_then_rehearses_retries_and_fallbacks(self):
        self.general["course_ids"] = [["g1", "g2"]]
        self.major["course_ids"] = ["910001"]
        job = Rehearsal(self.config, [self.user], endless=True)
        attempts = []

        def changed(item):
            if item.status == "sending":
                attempts.append(item.course_id)

        with patch("shiep.rehearsal.random", side_effect=[0.3, 0.7, 0.1, 0.6]):
            await job.run(changed)
        self.assertEqual(self.requests, [
            ("GET", BASE + ".action", {}),
            ("GET", BASE + "!defaultPage.action", {"electionProfile.id": "general"}),
            ("GET", BASE + "!data.action", {"profileId": "general"}),
            ("GET", BASE + "!defaultPage.action", {"electionProfile.id": "major"}),
            ("GET", BASE + "!data.action", {"profileId": "major"}),
        ])
        self.assertEqual(attempts, ["g1", "910001", "g1", "g2"])
        self.assertEqual(job.courses[0].receipts, ["full", "conflict", "verified"])
        self.assertEqual([c.status for c in job.courses], ["verified", "verified"])

    async def test_checks_every_choice_in_its_own_table_and_isolates_accounts(self):
        self.general["course_ids"] = [["g1", "m1", "missing"], "g2"]
        self.other["cookies"] = {"JSESSIONID": "expired", "SERVERNAME": "invalid"}
        self.other["tables"][0]["course_ids"] = ["g1"]
        job = Rehearsal(self.config, [self.user, self.other])
        await job.run(lambda item: None)
        group, valid, expired = job.courses
        self.assertEqual((group.status, group.attempts), ("invalid", 0))
        self.assertIn("m1, missing", group.message)
        self.assertEqual(valid.status, "verified")
        self.assertEqual((expired.status, expired.attempts), ("expired", 0))
        self.assertEqual(len(self.requests), 4)

    async def test_unavailable_table_does_not_block_other_checks_or_retry(self):
        self.general["course_ids"] = ["g1"]
        self.major["course_ids"] = ["m1"]
        job = Rehearsal(self.config, [self.user], endless=True)
        with patch.object(Registrar, "activate", side_effect=[EamsError("unavailable", "503"), "ok"]):
            async with asyncio.timeout(2):
                await job.run(lambda item: None)
        self.assertEqual([c.status for c in job.courses], ["unavailable", "verified"])
        self.assertEqual([r[2] for r in self.requests], [{}, {"profileId": "major"}])
