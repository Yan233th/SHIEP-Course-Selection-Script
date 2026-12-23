"""Local-only web interface over the same registrar and scheduler as main.py."""

import asyncio
import re
import tempfile
from pathlib import Path

from aiohttp import web

from config_loader import write_config
from course_data import counts, profile_ids
from eams import EamsError, catalog, fetch_enrollments, validate_account
from webui.runs import Runs
from webui.settings import ConfigError, Settings, StaleConfig, field, get_user, identifiers, require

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
        self.runs = Runs()
        self.titles = {}
        self.revision = None
        self.query_lock = asyncio.Lock()

    async def demo(self, app):
        from aiohttp.test_utils import TestServer
        from demo.mock_eams import demo_config, make_target

        with tempfile.TemporaryDirectory() as directory:
            async with TestServer(make_target(), host="127.0.0.1") as target:
                self.settings = Settings(Path(directory) / "config.toml", demo=True)
                write_config(self.settings.path, demo_config(str(target.make_url("/")).rstrip("/")))
                yield

    def require_idle(self):
        if self.runs.busy:
            raise web.HTTPConflict(text="Wait for the current run to finish")
        if self.query_lock.locked():
            raise web.HTTPConflict(text="A query is in progress. Try again shortly")

    def sync_titles(self, view, previous=None):
        if self.revision != (previous or view["revision"]):
            self.titles.clear()
        self.revision = view["revision"]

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
                    for cid in table["course_ids"]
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
                    ids = (
                        identifiers(data["ids"])
                        if "ids" in data
                        else {
                            str(cid)
                            for u in config.get("USER_CONFIGS", [])
                            for table in u.get("tables", [])
                            for cid in table.get("course_ids", [])
                        }
                    )
                    require(ids, "Add courses to your plan first")
                    enrollments = await fetch_enrollments(config)
                    return web.json_response({cid: counts(enrollments, cid) for cid in ids})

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


def make_app(path=Path("config.toml"), *, demo=False):
    ui = Interface(path)
    app = web.Application(middlewares=[local_requests])
    if demo:
        app.cleanup_ctx.append(ui.demo)
    app.on_response_prepare.append(headers)
    app.on_shutdown.append(ui.runs.shutdown)
    app.add_routes(
        [
            web.get("/", asset),
            web.get("/favicon.ico", asset),
            web.get(r"/{name:style\.css|app\.js|catalog\.js|settings\.js|board\.js|common\.js}", asset),
            web.get("/api/config", ui.config),
            web.post("/api/config", ui.save),
            web.post("/api/{action:catalog|check|validate}", ui.query),
            web.post("/api/runs", ui.start),
            web.post("/api/runs/{id}/stop", ui.stop),
            web.get("/api/events", ui.runs.events),
        ]
    )
    return app


def serve(*, demo, port):
    print("Local demo · Temporary settings" if demo else "University registrar · config.toml")
    web.run_app(
        make_app(demo=demo),
        host="127.0.0.1",
        port=port,
        handler_cancellation=True,
        access_log=None,
    )
