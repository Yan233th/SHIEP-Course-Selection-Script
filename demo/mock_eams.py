"""Run the project's real CLI against a fresh, loopback-only course system."""

import asyncio
import json
import sys
import tempfile
import tomllib
from pathlib import Path
from random import random, uniform

import tomli_w
from aiohttp import web
from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
BASE = "/eams/stdElectCourse"
COOKIES = {"JSESSIONID": "demo-student", "SERVERNAME": "demo-node"}


ACCOUNTS = {"林同学": COOKIES, "陈同学": {**COOKIES, "JSESSIONID": "demo-student-2"}}
TERM = {"projectId": "1", "semesterId": "demo-term"}


def demo_config(origin):
    return {
        "EAMS_ORIGIN": origin,
        "USER_CONFIGS": [
            {
                "label": label,
                "cookies": cookies,
                "tables": [
                    {"profileId": "general", "name": "通识选修", "course_ids": []},
                    {"profileId": "major", "name": "专业选修", "course_ids": []},
                ],
            }
            for label, cookies in ACCOUNTS.items()
        ],
        "INQUIRY": {"account": "林同学", **TERM},
    }


def make_target(*, randomize=True):
    profiles = json.loads(Path(__file__).with_name("courses.json").read_text(encoding="utf-8"))
    catalog = {c["id"]: c for courses in profiles.values() for c in courses}
    selected = set()
    transient_failures = set()
    drop = None

    def release_seat(course):
        course["enrolled"] = int(course["enrolled"]) - 1

    async def cancel_drop(app):
        if drop is not None:
            drop.cancel()

    @web.middleware
    async def verify_request(request, handler):
        if not any(
            all(request.cookies.get(k) == v for k, v in cookies.items()) for cookies in ACCOUNTS.values()
        ):
            raise web.HTTPUnauthorized()
        response = await handler(request)
        print(f"{request.method} {request.rel_url} -> {response.status}", flush=True)
        return response

    async def entry(request):
        return web.Response(text="模拟选课入口")

    async def profile(request):
        if request.query.get("electionProfile.id") not in profiles:
            raise web.HTTPNotFound()
        return web.Response(text="通识选修")

    async def lessons(request):
        courses = profiles.get(request.query.get("profileId"))
        if courses is None:
            raise web.HTTPNotFound()
        rows = [
            {
                **{k: c[k] for k in ("id", "no", "name", "credits")},
                "courseTypeName": c["type"],
                "teachers": c["teacher"],
            }
            for c in courses
        ]
        return web.Response(text="var lessonJSONs = " + json.dumps(rows, ensure_ascii=False) + ";")

    async def counts(request):
        if dict(request.query) != TERM:
            raise web.HTTPBadRequest()
        return web.json_response(
            {c["id"]: {"sc": c["enrolled"], "lc": c["limit"]} for c in catalog.values()}
        )

    async def enroll(request):
        nonlocal drop
        form = await request.post()
        course_id, _, flags = form.get("operator0", "").partition(":")
        courses = profiles.get(request.query.get("profileId"), [])
        if (
            form.get("optype") != "true"
            or flags != "true:0"
            or not any(c["id"] == course_id for c in courses)
        ):
            raise web.HTTPBadRequest()
        course = catalog[course_id]
        selection = (request.cookies["JSESSIONID"], course_id)
        status = 200
        if selection in selected:
            reply = "已经选过"
        elif course["limit"] == "N/A":
            # The mock registrar knows the class is full even when public counts are withheld.
            reply = "名额已满"
        elif int(course["enrolled"]) >= int(course["limit"]):
            reply = "名额已满"
            # One student drops m2 after the first rejection, even if several accounts are waiting.
            if randomize and course_id == "m2" and drop is None:
                drop = asyncio.get_running_loop().call_later(uniform(1, 5), release_seat, course)
        elif selection not in transient_failures and (course_id == "g3" or (randomize and random() < 0.2)):
            transient_failures.add(selection)
            status, reply = 503, "服务暂不可用（503）"
        else:
            selected.add(selection)
            course["enrolled"] = int(course["enrolled"]) + 1
            reply = "选课成功"
        print(f"  {course_id}: {reply}", flush=True)
        return web.Response(status=status, text=reply)

    app = web.Application(middlewares=[verify_request])
    app.on_cleanup.append(cancel_drop)
    app.add_routes(
        [
            web.get(BASE + ".action", entry),
            web.get(BASE + "!defaultPage.action", profile),
            web.get(BASE + "!data.action", lessons),
            web.get(BASE + "!queryStdCount.action", counts),
            web.post(BASE + "!batchOperator.action", enroll),
        ]
    )
    return app


async def cli(directory, option, answers=""):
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
    return text


async def main():
    async with TestServer(make_target(randomize=False), host="127.0.0.1") as target:
        with tempfile.TemporaryDirectory() as directory:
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
            (Path(directory) / "config.toml").write_text(tomli_w.dumps(config))
            for option, answers, expected in [
                ("--validate", "", ["Valid cookies: 2"]),
                ("--check", "", ["available courses: 1", "Unavailable courses: 1"]),
                ("--inquire", "id=g1\ny\ncourses\nn\nq\n", ["Enrolled: 34/40", "Successfully exported 1"]),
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
                ("--inquire", "\nn\nn\nq\n", ["Enrolled: 35/40", "Enrolled: 50/50"]),
                ("--add", "1\ng2,g3\n", ["Successfully added 2/2"]),
                ("--inquire", "id=g6\nn\ny\ng6\nq\n", ["Table: general", "Successfully added 1/1"]),
                ("--check", "", ["Total checked: 5", "available courses: 4"]),
            ]:
                output = await cli(directory, option, answers)
                if not all(s in output for s in expected):
                    raise RuntimeError(f"{option} returned unexpected output:\n{output}")
                print(f"  {option}: {', '.join(expected)}", flush=True)

            # Both accounts have the same table IDs. Choose the second account's first table.
            path = Path(directory) / "config.toml"
            path.write_text(tomli_w.dumps(demo_config(config["EAMS_ORIGIN"])))
            output = await cli(directory, "--inquire", "2\n\nn\ny\n1\nm1\ng2\nq\n")
            users = tomllib.loads(path.read_text())["USER_CONFIGS"]
            plans = [[table["course_ids"] for table in user["tables"]] for user in users]
            if plans != [[[], []], [["g2"], []]]:
                raise RuntimeError(f"Unexpected plans after catalog selection: {plans}\n{output}")
            print("  --inquire: results stayed with the selected account and table")


if __name__ == "__main__":
    asyncio.run(main())
