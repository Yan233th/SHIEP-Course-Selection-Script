import unittest

from aiohttp.test_utils import TestClient, TestServer

from shiep.course_data import parse_course_json, parse_profiles, parse_term
from simulator.server import BASE, COOKIES, TERM, make_target


class SimulatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_redirect_and_table_discovery(self):
        client = await self.enterAsyncContext(TestClient(TestServer(make_target())))
        response = await client.get(BASE + ".action", allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers["Location"], "/login")
        self.assertEqual((await client.get("/login")).status, 200)

        entry = await client.get(BASE + ".action", cookies=COOKIES)
        index = await client.get(BASE + "!innerIndex.action", cookies=COOKIES, params={"projectId": "1"})
        tables = parse_profiles(await entry.text())
        self.assertTrue(tables)
        self.assertEqual(tables, parse_profiles(await index.text()))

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
        numeric = next(row for row in rows if isinstance(row["id"], int))
        self.assertEqual(seats[str(numeric["id"])]["lc"], numeric["limitCount"])
