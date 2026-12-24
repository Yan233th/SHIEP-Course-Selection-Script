"""Exercise the real CLI as a subprocess with a private configuration."""

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

import tomli_w
from aiohttp.test_utils import TestServer

from simulator.server import ACCOUNTS, COOKIES, TERM, make_target, sample_config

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
    async def test_inspect_all_choices_but_select_only_one(self):
        target = await self.enterAsyncContext(TestServer(make_target(randomize=False)))
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = sample_config(str(target.make_url("/")).rstrip("/"))
        config["USER_CONFIGS"][0]["tables"][0]["course_ids"] = [["g4", "g2", "g1"], "g5"]
        (directory / "config.toml").write_text(tomli_w.dumps(config))
        self.assertIn("Total checked: 4", await cli(directory, "--check"))
        output = await cli(directory, "--start")
        self.assertIn("Course ID g4: Course full. Trying g2 next", output)
        self.assertIn("Course ID g2: Selection Succeeded!", output)
        self.assertIn("Course ID g5: Selection Succeeded!", output)
        self.assertNotIn("Course ID g1:", output)
        self.assertIn("No failed course selections.", output)
        config["USER_CONFIGS"][0]["tables"][0]["course_ids"] = [["g1", "g2"], "g5"]
        (directory / "config.toml").write_text(tomli_w.dumps(config))
        again = await cli(directory, "--start")
        self.assertIn("Course ID g2: Enrolled in an earlier run", again)
        self.assertNotIn("Course ID g1:", again)
        self.assertIn("Course ID g5: Already selected.", again)
        self.assertIn("Enrolled: 34/40", await cli(directory, "--inquire", "1\nid=g1\nn\nq\n"))

    async def test_read_only_workflow(self):
        target = await self.enterAsyncContext(TestServer(make_target(randomize=False)))
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = {
            "EAMS_ORIGIN": str(target.make_url("/")).rstrip("/"),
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
            ("--validate", "", ["Valid cookies: 2"]),
            ("--check", "", ["available courses: 1", "Unavailable courses: 1"]),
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
            output = await cli(directory, option, answers)
            for fragment in expected:
                self.assertIn(fragment, output)
        self.assertIn("g1", (directory / "courses.csv").read_text())

        path.write_text(tomli_w.dumps(sample_config(config["EAMS_ORIGIN"])))
        output = await cli(directory, "--inquire", "2\nprofileId=major\nn\nq\n")
        self.assertIn("Fetching courses for 陈同学", output)
        self.assertIn(f"semester ID: {TERM['semesterId']}", output)
        self.assertIn("Table: major", output)
        self.assertNotIn("Table: general", output)
