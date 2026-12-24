"""One live run and a bounded, reconnectable stream of receipts."""

import asyncio
import json
import logging
from datetime import datetime
from uuid import uuid4

from aiohttp import web

from shiep.config import eams_origin, field, require
from shiep.rehearsal import Rehearsal
from shiep.selection import Selection
from shiep.webui.settings import get_user

LOG_LIMIT = 160


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def course_details(choices):
    return choices[0] if len(choices) == 1 else {"choices": choices}


def progress(item):
    return {
        "id": item.course_id,
        "previous": item.previous.copy(),
        "status": item.status,
        "message": item.message,
        "attempts": item.attempts,
        "receipts": item.receipts.copy(),
    }


class Runs:
    def __init__(self):
        self.current = None
        self.worker = None
        self.listeners = set()

    @property
    def busy(self):
        return self.worker is not None and not self.worker.done()

    def start(self, config, data, title_for, *, rehearsal):
        if self.busy:
            raise web.HTTPConflict(text="A run is already in progress")
        if data.get("previous") != (self.current and self.current["id"]):
            raise web.HTTPConflict(text="Run history changed. Review the latest results first")
        labels = data.get("labels")
        endless = data.get("endless", False)
        require(isinstance(labels, list) and labels and type(endless) is bool, "Select an account to run")
        labels = [field(label) for label in labels]
        require(len(set(labels)) == len(labels), "Select each account only once")
        users = [get_user(config, label) for label in labels]
        job_type = Rehearsal if rehearsal else Selection
        job = job_type(config, users, endless=endless)
        courses = []
        for user, plan in job.plans:
            require(plan, "A selected account has no planned courses")
            require(
                all(user.get("cookies", {}).get(k) for k in ("JSESSIONID", "SERVERNAME")),
                f"Missing cookies for {user['label']}",
            )
            profiles = {str(t["profileId"]): t.get("name", "") for t in user["tables"]}
            for item in plan:
                choices = [{"id": cid, **title_for(item.label, item.profile, cid)} for cid in item.choices]
                courses.append(
                    {
                        "label": item.label,
                        "profileId": item.profile,
                        "table": profiles[item.profile],
                        **course_details(choices),
                        **progress(item),
                    }
                )
        self.current = {
            "id": uuid4().hex,
            "origin": eams_origin(config),
            "state": "running",
            "started": timestamp(),
            "rehearsal": rehearsal,
            "endless": endless,
            "courses": courses,
            "log": [],
        }
        self.stop_requested = job.stop
        self.worker = asyncio.create_task(self.execute(job))
        self.publish()
        return self.current["id"]

    async def execute(self, job):
        run = self.current
        indices = {id(item): index for index, item in enumerate(job.courses)}

        def changed(item):
            index = indices[id(item)]
            course = run["courses"][index]
            patch = progress(item)
            if item.lessons and not item.attempts:
                patch.update(course_details(item.lessons))
            course.update(patch)
            line = None
            if item.status != "sending":
                time = datetime.now().strftime("%H:%M:%S")
                switching = item.status == "queued" and item.previous
                result = item.message if switching else f"{item.course_id}  {item.message}"
                line = f"{time}  {item.label} / {item.profile} / {result}"
                run["log"].append(line)
                del run["log"][:-LOG_LIMIT]
            self.publish({"runId": run["id"], "index": index, "patch": patch, "line": line})

        try:
            await job.run(changed)
            run["state"] = "stopped" if job.stop.is_set() else "finished"
        except Exception:
            logging.exception("Unexpected selection failure")
            run["state"] = "error"
        finally:
            run["ended"] = timestamp()
            self.publish()

    def stop(self):
        if self.busy:
            self.stop_requested.set()
            self.current["state"] = "stopping"
            self.publish()

    def publish(self, change=None):
        for queue in self.listeners:
            if queue.full() or change is None or change == "close":
                # A slow client catches up with one fresh snapshot.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait("close" if change == "close" else None)
            else:
                queue.put_nowait(change)

    async def events(self, request):
        response = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store"}
        )
        await response.prepare(request)
        queue = asyncio.Queue(maxsize=32)
        self.listeners.add(queue)
        try:
            payload = None
            while payload != "close":
                if payload is None:
                    while not queue.empty():
                        queue.get_nowait()
                    payload = {"run": self.current, "logLimit": LOG_LIMIT, "canRehearse": True}
                encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                await response.write(f"data: {encoded}\n\n".encode())
                payload = await queue.get()
            return response
        finally:
            self.listeners.remove(queue)

    async def shutdown(self, app):
        if self.busy:
            self.stop()
            await self.worker
        self.publish("close")
