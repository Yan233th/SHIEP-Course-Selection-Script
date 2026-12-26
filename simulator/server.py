"""Loopback EAMS server with one shared catalog and per-account enrollments."""

import asyncio
import json
from datetime import datetime
from html import escape
from pathlib import Path
from random import random, uniform
from time import time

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


def make_target(*, randomize=True, opens_in=0):
    profiles = json.loads(Path(__file__).with_name("courses.json").read_text(encoding="utf-8"))
    catalog = {str(c["id"]): c for courses in profiles.values() for c in courses}
    opens_at = time() + opens_in
    opening = datetime.fromtimestamp(opens_at).strftime("%Y-%m-%d %H:%M:%S")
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
        if request.path == "/login":
            return web.Response(text="请先登录", content_type="text/html")
        if not any(
            all(request.cookies.get(k) == v for k, v in cookies.items()) for cookies in ACCOUNTS.values()
        ):
            raise web.HTTPFound(location="/login")
        return await handler(request)

    async def index(request):
        if request.path.endswith("!innerIndex.action") and request.query.get("projectId") != TERM["projectId"]:
            raise web.HTTPBadRequest()
        rows = "".join(
            f'<div><h2>{name}</h2><p>选课开放时间: {opening}</p>'
            f'<a href="{BASE}!defaultPage.action?electionProfile.id={pid}">进入选课</a></div>'
            for pid, name in TABLES.items()
        )
        return web.Response(text=f'<div class="ajax_container">{rows}</div>', content_type="text/html")

    async def profile(request):
        pid = request.query.get("electionProfile.id")
        if pid not in profiles:
            raise web.HTTPNotFound()
        script = f'{BASE}!queryStdCount.action?projectId={TERM["projectId"]}&amp;semesterId={TERM["semesterId"]}'
        page = (
            f'<script src="{BASE}!data.action?profileId={pid}"></script>'
            f'<script id="qr_script" src="{script}"></script>'
        )
        return web.Response(text=page, content_type="text/html")

    async def lessons(request):
        courses = profiles.get(request.query.get("profileId"))
        if courses is None:
            raise web.HTTPNotFound()
        # EAMS sends JavaScript literals with bare keys and single-quoted strings.
        rows = ",".join(
            f"{{id:{c['id']!r},no:{c['no']!r},name:{c['name']!r},credits:{c['credits']!r},"
            f"stdCount:{c['enrolled']!r},limitCount:{c['limit']!r},"
            f"courseTypeName:{c['type']!r},teachers:{c['teacher']!r}}}"
            for c in courses
        )
        return web.Response(text=f"var lessonJSONs = [{rows}];", content_type="text/javascript")

    async def counts(request):
        if dict(request.query) != TERM:
            raise web.HTTPBadRequest()
        rows = [f"{cid!r}:{{sc:{c['enrolled']!r},lc:{c['limit']!r}}}" for cid, c in catalog.items()]
        # The term also includes lessons outside the student's visible tables.
        rows.append("'990001':{sc:10,lc:30}")
        script = "window.lessonId2Counts = {" + ",".join(rows) + "}"
        return web.Response(text=script, content_type="text/javascript")

    async def enroll(request):
        nonlocal drop
        form = await request.post()
        course_id, _, flags = form.get("operator0", "").partition(":")
        courses = profiles.get(request.query.get("profileId"), [])
        if (
            form.get("optype") != "true"
            or flags != "true:0"
            or not any(str(c["id"]) == course_id for c in courses)
        ):
            raise web.HTTPBadRequest()
        if time() < opens_at:
            # The registrar returns an HTML receipt with HTTP 200 even when closed.
            page = (
                "<div><table><tr><td>操作失败:当前选课不开放</td></tr></table></div>"
                "<script>void 0;</script>"
            )
            return web.Response(text=page, content_type="text/html")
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
            # The receipt displays the course number but updates the table by lesson ID.
            page = (
                f"<table><tr><td><div>{escape(course['name'])}[{escape(course['no'])}]选课成功</br></div></td>"
                "<script>if (window.electCourseTable) {"
                f"window.electCourseTable.lessons({{id:{json.dumps(course['id'])}}})"
                ".update({virtualCost: 0, preElect: false, defaultElected: true, elected: true});"
                "}</script></tr></table>"
            )
            return web.Response(text=page, content_type="text/html")
        return web.Response(status=status, text=reply)

    app = web.Application(middlewares=[verify_request])
    app.on_cleanup.append(cancel_drop)
    app.add_routes(
        [
            web.get(BASE + ".action", index),
            web.get(BASE + "!innerIndex.action", index),
            web.get(BASE + "!defaultPage.action", profile),
            web.get(BASE + "!data.action", lessons),
            web.get(BASE + "!queryStdCount.action", counts),
            web.post(BASE + "!batchOperator.action", enroll),
        ]
    )
    return app
