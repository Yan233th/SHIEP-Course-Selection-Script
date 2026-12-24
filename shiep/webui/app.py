"""Local-only web interface over the same registrar and scheduler as main.py."""

import asyncio
import re
from pathlib import Path

from aiohttp import web

from shiep.config import ConfigError, field, identifier, lesson_ids, require
from shiep.course_data import profile_ids
from shiep.eams import EamsError, Registrar, catalog, fetch_enrollments, validate_account
from shiep.enrollments import Enrollments
from shiep.webui.runs import Runs
from shiep.webui.settings import Settings, StaleConfig, account_cookies, get_user

STATIC = Path(__file__).with_name("static")


@web.middleware
async def local_requests(request, handler):
    host = request.headers.get("Host", "")
    if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::\d{1,5})?", host, re.I):
        raise web.HTTPForbidden()
    origin = request.headers.get("Origin")
    if (origin or request.method == "POST") and origin != f"http://{host}":
        raise web.HTTPForbidden()
    if request.method == "POST" and request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        return await handler(request)
    except StaleConfig as exc:
        raise web.HTTPConflict(text=str(exc)) from exc
    except ConfigError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    except EamsError as exc:
        raise web.HTTPBadGateway(text=str(exc)) from exc


async def headers(request, response):
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'",
        }
    )


async def body(request):
    try:
        data = await request.json()
    except (ValueError, RecursionError) as exc:
        raise web.HTTPBadRequest(text="Invalid request body") from exc
    require(isinstance(data, dict), "Invalid request body")
    return data


class Interface:
    def __init__(self, path):
        self.settings = Settings(path)
        self.runs = Runs(path)
        self.titles = {}
        self.revision = None
        self.origin = None
        self.query_lock = asyncio.Lock()

    def require_idle(self):
        if self.runs.busy:
            raise web.HTTPConflict(text="Wait for the current run to finish")
        if self.query_lock.locked():
            raise web.HTTPConflict(text="A query is in progress. Try again shortly")

    def sync_titles(self, view, previous=None):
        if self.origin != view["origin"] or self.revision != (previous or view["revision"]):
            self.titles.clear()
        self.revision = view["revision"]
        self.origin = view["origin"]

    def read(self, revision=None):
        config, view = self.settings.read(revision)
        self.sync_titles(view)
        return config, view

    def title(self, label, profile, course_id):
        return self.titles.get(label, {}).get(profile, {}).get(course_id, {})

    def config_response(self, view):
        for account in view["accounts"]:
            for table in account["tables"]:
                table["details"] = {
                    cid: info
                    for cid in lesson_ids(table["course_ids"])
                    if (info := self.title(account["label"], table["profileId"], cid))
                }
        return web.json_response(view)

    async def config(self, request):
        return self.config_response(self.read()[1])

    async def save(self, request):
        data = await body(request)
        self.require_idle()
        view = self.settings.save(data)
        self.sync_titles(view, data["revision"])
        if data["action"] == "account":
            self.titles.pop(data.get("previous"), None)
        elif data["action"] == "remove":
            self.titles.pop(data["label"].strip(), None)
        return self.config_response(view)

    async def query(self, request):
        data = await body(request)
        self.require_idle()
        config, _ = self.read(field(data.get("revision")))
        async with self.query_lock:
            match request.match_info["action"]:
                case "tables":
                    previous = data.get("previous")
                    user = get_user(config, previous) if previous is not None else {}
                    async with Registrar(config, {"cookies": account_cookies(user, data)}) as client:
                        await client.enter()
                        return web.json_response(await client.tables())
                case "validate":
                    labels = (
                        [data["label"]]
                        if "label" in data
                        else [u["label"] for u in config.get("USER_CONFIGS", [])]
                    )
                    users = [get_user(config, label) for label in labels]
                    require(users, "Add an account first")
                    results = await asyncio.gather(*(validate_account(config, user) for user in users))
                    return web.json_response(
                        [{"label": label, **result} for label, result in zip(labels, results)]
                    )
                case "catalog":
                    label = field(data.get("label"))
                    user = get_user(config, label)
                    profiles = profile_ids(user)
                    require(profiles, "Add a course table first")
                    if data.get("profileId") is not None:
                        require(data["profileId"] in profiles, "Course table not found")
                        profiles = [data["profileId"]]
                    result = await catalog(config, user, profiles)
                    titles = self.titles.setdefault(label, {})
                    for pid in profiles:
                        titles.pop(pid, None)
                    for pid, rows in result["tables"].items():
                        titles[pid] = {
                            row["id"]: {key: row[key] for key in ("name", "teacher", "credits", "no", "type")}
                            for row in rows
                        }
                    return web.json_response(result)
                case "check":
                    return web.json_response(await fetch_enrollments(config))

    async def records(self, request):
        data = await body(request)
        _, view = self.read(field(data.get("revision")))
        records = Enrollments(view["origin"], self.settings.path)
        return web.json_response({
            user["label"]: {
                table["profileId"]: records.table(user["label"], table["profileId"])
                for table in user["tables"]
            }
            for user in view["accounts"]
        })

    async def clear_record(self, request):
        data = await body(request)
        self.require_idle()
        config, view = self.read(field(data.get("revision")))
        label = field(data.get("label"))
        profile, lesson = identifier(data.get("profileId")), identifier(data.get("id"))
        require(profile in profile_ids(get_user(config, label)), "Course table not found")
        require(data.get("verifiedAbsent") is True, "Check your enrollment in the portal first")
        records = Enrollments(view["origin"], self.settings.path)
        previous = records.table(label, profile).get(lesson)
        if not previous or data.get("outcome") != previous:
            raise web.HTTPConflict(text="Enrollment record changed. Review the plan again")
        records.record(label, profile, lesson, None)
        return web.json_response({"cleared": True})

    async def start(self, request):
        data = await body(request)
        self.require_idle()
        config, _ = self.read(field(data.get("revision")))
        run_id = self.runs.start(config, data, self.title)
        return web.json_response({"id": run_id}, status=201)

    async def stop(self, request):
        if not self.runs.current or request.match_info["id"] != self.runs.current["id"]:
            raise web.HTTPNotFound(text="Run not found")
        self.runs.stop()
        return web.json_response({"state": self.runs.current["state"]})


async def asset(request):
    if request.path == "/favicon.ico":
        return web.Response(status=204)
    return web.FileResponse(STATIC / (request.match_info.get("name") or "index.html"))


def make_app(path=Path("config.toml")):
    ui = Interface(path)
    app = web.Application(middlewares=[local_requests])
    app.on_response_prepare.append(headers)
    app.on_shutdown.append(ui.runs.shutdown)
    app.add_routes(
        [
            web.get("/", asset),
            web.get("/favicon.ico", asset),
            web.get(r"/{name:style\.css|app\.js|catalog\.js|settings\.js|board\.js|common\.js}", asset),
            web.get("/api/config", ui.config),
            web.post("/api/config", ui.save),
            web.post("/api/{action:tables|catalog|check|validate}", ui.query),
            web.post("/api/records", ui.records),
            web.post("/api/records/clear", ui.clear_record),
            web.post("/api/runs", ui.start),
            web.post("/api/runs/{id}/stop", ui.stop),
            web.get("/api/events", ui.runs.events),
        ]
    )
    return app


def serve(*, port):
    web.run_app(
        make_app(),
        host="127.0.0.1",
        port=port,
        handler_cancellation=True,
        access_log=None,
    )
