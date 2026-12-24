"""Loopback EAMS server with one shared catalog and per-account enrollments."""

import asyncio
import json
from pathlib import Path
from random import random, uniform

from aiohttp import web

BASE = "/eams/stdElectCourse"
COOKIES = {"JSESSIONID": "demo-student", "SERVERNAME": "demo-node"}


ACCOUNTS = {"林同学": COOKIES, "陈同学": {**COOKIES, "JSESSIONID": "demo-student-2"}}
TERM = {"projectId": "1", "semesterId": "386"}
TABLES = {"general": "通识选修", "major": "专业选修"}


def sample_config(origin):
    return {
        "EAMS_ORIGIN": origin,
        "USER_CONFIGS": [
            {
                "label": label,
                "cookies": cookies,
                "tables": [{"profileId": pid, "name": name, "course_ids": []} for pid, name in TABLES.items()],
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
        return await handler(request)

    async def entry(request):
        return web.Response(text="模拟选课入口")

    async def index(request):
        if request.query.get("projectId") != TERM["projectId"]:
            raise web.HTTPBadRequest()
        rows = "".join(
            f'<div><h2>{name}</h2><div><a href="{BASE}!defaultPage.action?electionProfile.id={pid}">'
            'Enter</a></div></div>' for pid, name in TABLES.items()
        )
        return web.Response(text=f'<div class="ajax_container">{rows}</div>', content_type="text/html")

    async def profile(request):
        if request.query.get("electionProfile.id") not in profiles:
            raise web.HTTPNotFound()
        script = f'{BASE}!queryStdCount.action?projectId={TERM["projectId"]}&amp;semesterId={TERM["semesterId"]}'
        return web.Response(text=f'<script id="qr_script" src="{script}"></script>', content_type="text/html")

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
        return web.Response(status=status, text=reply)

    app = web.Application(middlewares=[verify_request])
    app.on_cleanup.append(cancel_drop)
    app.add_routes(
        [
            web.get(BASE + ".action", entry),
            web.get(BASE + "!innerIndex.action", index),
            web.get(BASE + "!defaultPage.action", profile),
            web.get(BASE + "!data.action", lessons),
            web.get(BASE + "!queryStdCount.action", counts),
            web.post(BASE + "!batchOperator.action", enroll),
        ]
    )
    return app
