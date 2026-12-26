import asyncio
import unittest
from unittest.mock import call, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from shiep.course_data import parse_course_json, parse_profiles, parse_term
from shiep.eams import EamsError, Registrar, catalog, fetch_enrollments, selection_receipt
from shiep.selection import Selection
from simulator.server import BASE, COOKIES, TERM, make_target, sample_config


class SimulatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_redirect_and_table_discovery(self):
        client = await self.enterAsyncContext(TestClient(TestServer(make_target())))
        response = await client.get(BASE + ".action", allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers["Location"], "/login")
        self.assertEqual((await client.get("/login")).status, 200)

        entry = await client.get(BASE + ".action", cookies=COOKIES)
        index = await client.get(BASE + "!innerIndex.action", cookies=COOKIES, params={"projectId": "1"})
        for response in (entry, index):
            self.assertEqual(response.status, 200)
            self.assertEqual(parse_profiles(await response.text()), [
                {"profileId": "general", "name": "通识选修"},
                {"profileId": "major", "name": "专业选修"},
            ])

    async def test_script_responses_link_numeric_lessons_to_string_count_keys(self):
        client = await self.enterAsyncContext(TestClient(TestServer(make_target()), cookies=COOKIES))
        page = await client.get(BASE + "!defaultPage.action", params={"electionProfile.id": "major"})
        self.assertEqual(parse_term(await page.text()), TERM)
        lessons = await client.get(BASE + "!data.action", params={"profileId": "major"})
        counts = await client.get(BASE + "!queryStdCount.action", params=TERM)
        self.assertEqual(lessons.content_type, "text/javascript")
        self.assertEqual(counts.content_type, "text/javascript")
        rows = parse_course_json(await lessons.text(), list)
        seats = parse_course_json(await counts.text(), dict)
        self.assertEqual([row["id"] for row in rows], ["m1", "m2", "m3", 910001])
        self.assertEqual((rows[-1]["no"], rows[-1]["limitCount"]), ("EE321.01", 60))
        self.assertEqual(seats["910001"], {"sc": 0, "lc": 60})
        self.assertEqual(seats["m3"], {"sc": "N/A", "lc": "N/A"})
        self.assertEqual(seats["990001"], {"sc": 10, "lc": 30})

    async def test_closed_submission_is_an_html_receipt_with_http_200(self):
        target = TestServer(make_target(opens_in=60))
        client = await self.enterAsyncContext(TestClient(target, cookies=COOKIES))
        response = await client.post(
            BASE + "!batchOperator.action",
            params={"profileId": "major"},
            data={"optype": "true", "operator0": "910001:true:0"},
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "text/html")
        page = await response.text()
        self.assertIn("<td>操作失败:当前选课不开放</td>", page)
        with self.assertRaises(EamsError) as caught:
            selection_receipt(page, course_id="910001")
        self.assertEqual(caught.exception.code, "closed")
        counts = await client.get(BASE + "!queryStdCount.action", params=TERM)
        self.assertEqual(parse_course_json(await counts.text(), dict)["910001"]["sc"], 0)

    async def test_success_reports_the_course_number_and_updates_the_lesson_id(self):
        target = TestServer(make_target(randomize=False))
        client = await self.enterAsyncContext(TestClient(target, cookies=COOKIES))
        response = await client.post(
            BASE + "!batchOperator.action",
            params={"profileId": "major"},
            data={"optype": "true", "operator0": "910001:true:0"},
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "text/html")
        page = await response.text()
        self.assertIn("信号与系统[EE321.01]选课成功", page)
        self.assertIn("lessons({id:910001})", page)
        self.assertIn("elected: true", page)
        self.assertEqual(selection_receipt(page, course_id="910001")[0], "selected")
        config = sample_config(str(target.make_url("/")).rstrip("/"))
        async with Registrar(config, config["USER_CONFIGS"][0]) as registrar:
            self.assertEqual((await registrar.select("major", "910001"))[0], "already")
        self.assertEqual((await fetch_enrollments(config))["910001"], {"enrolled": 1, "limit": 60})

    async def test_only_submissions_wait_for_opening(self):
        @web.middleware
        async def notices(request, handler):
            response = await handler(request)
            if request.path == BASE + ".action":
                response.text += "<p>选课尚未开始</p>"
            elif request.path == BASE + "!defaultPage.action":
                response.text += "<script>const warning = '当前选课不开放'</script>"
            elif request.method == "POST" and "当前选课不开放" in response.text:
                response.headers["Retry-After"] = "15"
            return response

        clock = self.enterContext(patch("simulator.server.time", return_value=1000))
        app = make_target(randomize=False, opens_in=10)
        app.middlewares.insert(0, notices)
        target = await self.enterAsyncContext(TestServer(app))
        config = sample_config(str(target.make_url("/")).rstrip("/"))
        config["MAX_ATTEMPTS"] = 1
        user = config["USER_CONFIGS"][0]
        first, second = user["tables"]
        first["course_ids"] = ["g1"]
        second["course_ids"] = ["910001"]
        before = await catalog(config, user)
        self.assertEqual(before["term"], TERM)
        self.assertEqual(before["counts"]["910001"]["enrolled"], 0)
        receipts = []

        def changed(item):
            if item.status != "sending" and item.receipts:
                receipts.append((item.course_id, item.receipts[-1]))
            if item.status == "waiting":
                clock.return_value = 1010

        with patch.object(Selection, "wait", return_value=True) as wait:
            async with asyncio.timeout(3):
                await Selection(config, [user]).run(changed)
        self.assertEqual(wait.await_args_list, [call(0.2), call(0.2), call(15), call(0.2)])
        self.assertEqual(receipts, [("g1", "closed"), ("g1", "selected"), ("910001", "selected")])
        after = await fetch_enrollments(config)
        self.assertEqual(after["g1"]["enrolled"], before["counts"]["g1"]["enrolled"] + 1)
        self.assertEqual(after["910001"]["enrolled"], 1)
