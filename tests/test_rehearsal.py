import asyncio
import unittest
from unittest.mock import call, patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from shiep.eams import EamsError, Registrar
from shiep.rehearsal import Rehearsal
from simulator.server import BASE, COOKIES, make_target, sample_config


class RehearsalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = {}

        @web.middleware
        async def record(request, handler):
            session = request.cookies.get("JSESSIONID")
            self.requests.setdefault(session, []).append((request.method, request.path, dict(request.query)))
            return await handler(request)

        app = make_target(opens_in=60)
        app.middlewares.insert(0, record)
        server = await self.enterAsyncContext(TestServer(app))
        self.config = sample_config(str(server.make_url("/")).rstrip("/"))
        self.user, self.other = self.config["USER_CONFIGS"]
        self.general, self.major = self.user["tables"]
        self.enterContext(patch("shiep.selection.ACCOUNT_GAP", 0))
        self.outcome = self.enterContext(patch("shiep.rehearsal.random", return_value=0.9))

    async def test_only_reads_used_tables_then_rehearses_retries_and_fallbacks(self):
        self.general["course_ids"] = [["g1", "g2"]]
        self.major["course_ids"] = ["910001"]
        job = Rehearsal(self.config, [self.user], endless=True)
        attempts = []

        def changed(item):
            if item.status == "sending":
                attempts.append(item.course_id)

        self.outcome.side_effect = [0.3, 0.7, 0.1, 0.6]
        await job.run(changed)
        self.assertEqual(self.requests, {COOKIES["JSESSIONID"]: [
            ("GET", BASE + ".action", {}),
            ("GET", BASE + "!defaultPage.action", {"electionProfile.id": "general"}),
            ("GET", BASE + "!data.action", {"profileId": "general"}),
            ("GET", BASE + "!defaultPage.action", {"electionProfile.id": "major"}),
            ("GET", BASE + "!data.action", {"profileId": "major"}),
        ]})
        self.assertEqual(attempts, ["g1", "910001", "g1", "g2"])
        group, single = job.courses
        self.assertEqual((group.course_id, group.status, group.attempts), ("g2", "verified", 3))
        self.assertEqual(group.receipts, ["full", "conflict", "verified"])
        self.assertEqual(group.previous, [(2, "conflict")])
        self.assertEqual((single.course_id, single.status, single.attempts), ("910001", "verified", 1))
        self.assertEqual(single.receipts, ["verified"])

    async def test_checks_every_choice_in_its_own_table_and_isolates_accounts(self):
        self.general["course_ids"] = [["g1", "m1", "missing"], "g2"]
        self.other["cookies"] = {"JSESSIONID": "expired", "SERVERNAME": "invalid"}
        self.other["tables"][0]["course_ids"] = ["g1"]
        job = Rehearsal(self.config, [self.user, self.other])
        await job.run(lambda item: None)
        group, valid, expired = job.courses
        self.assertEqual((group.label, group.status, group.attempts, group.receipts), ("林同学", "invalid", 0, []))
        self.assertEqual([(row["id"], row.get("missing", False)) for row in group.lessons], [
            ("g1", False), ("m1", True), ("missing", True),
        ])
        self.assertIn("m1, missing", group.message)
        self.assertEqual((valid.course_id, valid.status, valid.attempts), ("g2", "verified", 1))
        self.assertEqual((expired.label, expired.status, expired.attempts, expired.receipts), ("陈同学", "expired", 0, []))
        self.outcome.assert_called_once_with()
        self.assertEqual(self.requests, {
            COOKIES["JSESSIONID"]: [
                ("GET", BASE + ".action", {}),
                ("GET", BASE + "!defaultPage.action", {"electionProfile.id": "general"}),
                ("GET", BASE + "!data.action", {"profileId": "general"}),
            ],
            "expired": [("GET", BASE + ".action", {})],
        })

    async def test_unavailable_table_does_not_block_other_checks_or_retry(self):
        self.general["course_ids"] = ["g1"]
        self.major["course_ids"] = ["m1"]
        job = Rehearsal(self.config, [self.user], endless=True)
        with patch.object(Registrar, "activate", side_effect=[EamsError("unavailable", "503"), "ok"]) as activate:
            async with asyncio.timeout(2):
                await job.run(lambda item: None)
        self.assertEqual(activate.await_args_list, [call("general"), call("major")])
        self.assertEqual([(c.course_id, c.status, c.attempts, c.receipts) for c in job.courses], [
            ("g1", "unavailable", 0, []), ("m1", "verified", 1, ["verified"]),
        ])
        self.outcome.assert_called_once_with()
        self.assertEqual(self.requests, {COOKIES["JSESSIONID"]: [
            ("GET", BASE + ".action", {}),
            ("GET", BASE + "!data.action", {"profileId": "major"}),
        ]})
