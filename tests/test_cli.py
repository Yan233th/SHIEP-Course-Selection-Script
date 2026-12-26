"""Exercise the real CLI as a subprocess with a private configuration."""

import asyncio
import csv
import sys
import tempfile
import unittest
from pathlib import Path

import tomli_w
from aiohttp import web
from aiohttp.test_utils import TestServer

from simulator.server import ACCOUNTS, BASE, COOKIES, TERM, make_target, sample_config

ROOT = Path(__file__).resolve().parents[1]


async def cli(directory, option, answers=""):
    path = directory / "config.toml"
    original = path.read_bytes()
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-B",
        str(ROOT / "main.py"),
        option,
        cwd=directory,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(answers.encode()), 15)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    text = output.decode()
    if process.returncode:
        raise RuntimeError(text)
    if path.read_bytes() != original:
        raise AssertionError(f"{option} modified config.toml")
    return text


class CliTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.posts = []
        self.lookups = []
        self.post_reply = None

        @web.middleware
        async def record(request, handler):
            if request.method == "POST":
                self.posts.append((
                    request.path, dict(request.cookies), dict(request.query), dict(await request.post()),
                ))
            if request.path == BASE + "!queryStdCount.action":
                self.lookups.append((dict(request.cookies), dict(request.query)))
            response = await handler(request)
            if request.method == "POST" and self.post_reply is not None:
                response.text = self.post_reply
            return response

        app = make_target(randomize=False)
        app.middlewares.insert(0, record)
        target = await self.enterAsyncContext(TestServer(app))
        self.origin = str(target.make_url("/")).rstrip("/")
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def assert_submissions(self, lessons):
        self.assertEqual(self.posts, [
            (BASE + "!batchOperator.action", COOKIES, {"profileId": "general"},
             {"optype": "true", "operator0": f"{lesson}:true:0"})
            for lesson in lessons
        ])
        self.posts.clear()

    async def test_inspect_all_choices_but_select_only_one(self):
        directory = self.directory
        config = sample_config(self.origin)
        config["MAX_ATTEMPTS"] = 2
        config["USER_CONFIGS"][0]["tables"][0]["course_ids"] = [["g4", "g2", "g1"], "g5"]
        (directory / "config.toml").write_text(tomli_w.dumps(config))
        report = await cli(directory, "--check")
        self.assertEqual([line for line in report.splitlines() if line.startswith("[")], [
            "[Unavailable] User: 林同学 Table: general Course: g4",
            "[Available] User: 林同学 Table: general Course: g2",
            "[Available] User: 林同学 Table: general Course: g1",
            "[Available] User: 林同学 Table: general Course: g5",
        ])
        self.assertIn("Total checked: 4", report)
        self.assert_submissions([])
        output = await cli(directory, "--start")
        self.assert_submissions(["g4", "g5", "g4", "g2"])
        self.assertEqual(output.count("Course ID g4: Course full"), 2)
        self.assertIn("Course ID g4: Course full. Trying g2 next", output)
        self.assertIn("Course ID g2: Selection Succeeded!", output)
        self.assertIn("Course ID g5: Selection Succeeded!", output)
        self.assertNotIn("Course ID g1:", output)
        self.assertIn("No failed course selections.", output)

        config["USER_CONFIGS"][0]["tables"][0]["course_ids"] = [["g1", "g2"]]
        (directory / "config.toml").write_text(tomli_w.dumps(config))
        self.assertIn("Course ID g1: Selection Succeeded!", await cli(directory, "--start"))
        self.assert_submissions(["g1"])
        self.assertEqual(list(directory.iterdir()), [directory / "config.toml"])

    async def test_empty_receipt_cannot_pass_as_success_or_trigger_a_fallback(self):
        config = sample_config(self.origin)
        config["USER_CONFIGS"][0]["tables"][0]["course_ids"] = [["g1", "g2"]]
        (self.directory / "config.toml").write_text(tomli_w.dumps(config))
        self.post_reply = ""
        output = await cli(self.directory, "--start")
        self.assert_submissions(["g1"])
        self.assertNotIn("Selection Succeeded", output)
        self.assertNotIn("No failed course selections", output)
        self.assertEqual(output.splitlines()[-2:], [
            "Summary of failed or unconfirmed course selections:",
            "User 林同学 (general) - Course ID g1: Result unclear. Check the portal before retrying",
        ])

    async def test_inquiry_and_selection_leave_the_configuration_unchanged(self):
        directory = self.directory
        config = {
            "EAMS_ORIGIN": self.origin,
            "INQUIRY": {"account": "Seats", **TERM},
            "USER_CONFIGS": [
                {
                    "label": "Demo",
                    "cookies": COOKIES,
                    "tables": [{"profileId": "general", "course_ids": ["g1", "g4"]}],
                },
                {"label": "Seats", "cookies": ACCOUNTS["陈同学"], "tables": []},
            ],
        }
        path = directory / "config.toml"
        path.write_text(tomli_w.dumps(config))
        for option, answers, expected in [
            ("--validate", "", ["Valid cookies: 2", "Invalid cookies: 0", "Unable to verify: 0"]),
            ("--check", "", ["available courses: 1", "Unavailable courses: 1", "Unknown courses: 0"]),
            ("--inquire", "id=g1\ny\ncourses\nq\n", ["Enrolled: 34/40", "Successfully exported 1"]),
            (
                "--start",
                "",
                ["Course ID g1: Selection Succeeded!", "Course ID g4: Failed (reason: Course full)"],
            ),
            (
                "--start",
                "",
                ["Course ID g1: Already selected.", "Course ID g4: Failed (reason: Course full)"],
            ),
            ("--inquire", "\nn\nq\n", ["Enrolled: 35/40", "Enrolled: 50/50"]),
        ]:
            with self.subTest(option=option, expected=expected):
                output = await cli(directory, option, answers)
                for fragment in expected:
                    self.assertIn(fragment, output)
                if option == "--start":
                    self.assert_submissions(["g1"] + ["g4"] * 10)
                    self.assertEqual(output.splitlines()[-1], "User Demo (general) - Course ID g4: Course full")
                else:
                    self.assert_submissions([])
                lookups = [(ACCOUNTS["陈同学"], TERM)] if option in ("--inquire", "--check") else []
                self.assertEqual(self.lookups, lookups)
                self.lookups.clear()
        with (directory / "courses.csv").open(encoding="utf-8-sig", newline="") as file:
            self.assertEqual(list(csv.DictReader(file)), [{
                "id": "g1", "profileId": "general", "no": "GE101.01", "name": "建筑与城市阅读",
                "teacher": "沈清", "type": "人文艺术", "credits": "2", "enrolled": "34", "limit": "40",
            }])

        path.write_text(tomli_w.dumps(sample_config(config["EAMS_ORIGIN"])))
        output = await cli(directory, "--inquire", "2\nprofileId=major\nn\nq\n")
        self.assert_submissions([])
        self.assertEqual(self.lookups, [(COOKIES, TERM)])
        self.assertIn("Fetching courses for 陈同学", output)
        self.assertIn(f"semester ID: {TERM['semesterId']}", output)
        self.assertIn("Table: major", output)
        self.assertNotIn("Table: general", output)
