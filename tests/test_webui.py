import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from shiep.config import write_config
from shiep.eams import EamsError, Registrar, check_response
from shiep.selection import Selection
from shiep.webui.app import make_app
from shiep.webui.runs import LOG_LIMIT
from simulator.server import ACCOUNTS, BASE, COOKIES, TERM, make_target, sample_config
from tests.receipts import CLASS_ONLY, CONFLICT, DECLINED, ENROLLED, NO_GROUP, PERCENT_LIMIT, batch_receipt


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "config.toml"
        self.random = self.enterContext(patch("simulator.server.random", return_value=0.5))
        self.submissions = {}
        self.intercept = None

        @web.middleware
        async def record(request, handler):
            if request.method == "POST":
                form = await request.post()
                session = request.cookies.get("JSESSIONID")
                self.submissions.setdefault(session, []).append((request.query.get("profileId"), form.get("operator0")))
            if self.intercept:
                return await self.intercept(request, handler)
            return await handler(request)

        app = make_target()
        app.middlewares.insert(0, record)
        target = await self.enterAsyncContext(TestServer(app))
        self.server = str(target.make_url("/")).rstrip("/")
        path = self.path.with_name("sample.toml")
        write_config(path, sample_config(self.server))
        self.client = await self.enterAsyncContext(TestClient(TestServer(make_app(path))))
        self.origin = str(self.client.make_url("/")).rstrip("/")
        self.config = await (await self.client.get("/api/config")).json()

    async def post(self, path, status=200, **data):
        payload = {"revision": self.config["revision"], **data}
        async with self.client.post(
            "/api/" + path, json=payload, headers={"Origin": self.origin}
        ) as response:
            text = await response.text()
            self.assertEqual(response.status, status, text)
            self.assertNotIn("demo-student", text)
            self.assertNotIn("demo-node", text)
            if status >= 400:
                return text
            result = json.loads(text)
            if path == "config":
                self.config = result
            return result

    async def event(self, response, state=None):
        async with asyncio.timeout(6):
            while True:
                raw = await response.content.readuntil(b"\n\n")
                self.assertTrue(raw.startswith(b"data: "), raw)
                self.assertNotIn(b"demo-student", raw)
                data = json.loads(raw[6:])
                if state is None or data.get("run", {}).get("state") == state:
                    return data

    async def test_single_and_batch_validation_without_disclosing_cookies(self):
        self.assertEqual(self.config["origin"], self.server)
        self.assertNotIn("demo-student", json.dumps(self.config))
        results = await self.post("validate")
        self.assertEqual([(row["label"], row["status"]) for row in results], [
            ("林同学", "valid"), ("陈同学", "valid"),
        ])
        await self.post(
            "config",
            action="account",
            label="A",
            tables=[{"profileId": "general"}],
            JSESSIONID="wrong",
            SERVERNAME="wrong",
        )
        result, = await self.post("validate", label="A")
        self.assertEqual((result["label"], result["status"]), ("A", "expired"))
        self.assertIn("Session expired", await self.post("catalog", status=502, label="A"))
        self.assertEqual(self.submissions, {})

    async def test_proxy_settings_never_proxy_loopback(self):
        form = dict(action="network")
        self.assertEqual(self.config["proxy"], "")
        await self.post("config", status=400, **form, proxy="http://localhost")
        await self.post("config", **form, proxy="http://localhost:9999")
        view = await (await self.client.get("/api/config")).json()
        self.assertEqual(view["proxy"], "http://localhost:9999")
        self.assertEqual(view["origin"], self.server)
        self.assertFalse(view["isDefaultOrigin"])
        with patch("shiep.eams.ProxyConnector.from_url", side_effect=AssertionError("unexpected proxy")):
            result, = await self.post("validate", label="林同学")
            self.assertEqual((result["label"], result["status"]), ("林同学", "valid"))
            catalog = await self.post("catalog", label="林同学", profileId="general")
            self.assertEqual(list(catalog["tables"]), ["general"])
            self.assertEqual([row["id"] for row in catalog["tables"]["general"]], ["g1", "g2", "g3", "g4", "g5", "g6"])
            self.assertEqual(catalog["warnings"], [])
        await self.post("config", **form, proxy="")
        self.assertEqual(self.config["proxy"], "")

    async def test_campus_client_uses_configured_proxy_only_when_enabled(self):
        address = "socks5://127.0.0.1:1080"
        config = {"USE_PROXY": True, "proxies": {"all": address}}
        user = {"cookies": {"JSESSIONID": "student", "SERVERNAME": "node"}}
        with patch("shiep.eams.ProxyConnector.from_url", return_value=None) as connector:
            async with Registrar(config, user):
                connector.assert_called_once_with(address)
            config["USE_PROXY"] = False
            async with Registrar(config, user):
                connector.assert_called_once()

    async def test_socks5h_uses_proxy_dns(self):
        address = "socks5h://user:pass@[::1]:1080"
        config = {"USE_PROXY": True, "proxies": {"all": address}}
        with patch("shiep.eams.ProxyConnector.from_url", return_value=None) as connector:
            async with Registrar(config, {"cookies": COOKIES}):
                connector.assert_called_once_with("socks5://user:pass@[::1]:1080", rdns=True)

    async def test_network_settings_cannot_redirect_saved_accounts(self):
        await self.post(
            "config",
            status=400,
            action="network",
            proxy="http://localhost:9999",
            origin="https://other.example",
            clearCookies=True,
        )
        self.assertEqual(await (await self.client.get("/api/config")).json(), self.config)
        self.assertEqual([row["status"] for row in await self.post("validate")], ["valid", "valid"])

    async def test_proxy_edit_preserves_titles_for_reload_and_selection(self):
        await self.post("catalog", label="林同学", profileId="general")
        await self.post(
            "config",
            action="plan",
            edits=[{"label": "林同学", "profileId": "general", "course_ids": ["g1"]}],
        )
        await self.post(
            "config",
            action="network",
            proxy="socks5://127.0.0.1:1080",
        )
        view = await (await self.client.get("/api/config")).json()
        self.assertEqual(view["accounts"][0]["tables"][0]["details"]["g1"]["teacher"], "沈清")
        await self.post("runs", status=201, labels=["林同学"])
        async with self.client.get("/api/events") as events:
            result = (await self.event(events, "finished"))["run"]
        self.assertEqual(result["courses"][0]["teacher"], "沈清")
        self.assertEqual(result["courses"][0]["status"], "selected")

    async def test_idle_ui_and_static_assets_are_local(self):
        with patch.object(Registrar, "request") as network:
            async with TestClient(TestServer(make_app(self.path))) as client:
                async with client.get("/api/config") as response:
                    config = await response.json()
                    self.assertEqual(config["origin"], "https://jw.shiep.edu.cn")
                    self.assertTrue(config["isDefaultOrigin"])
                    self.assertEqual(config["accounts"], [])
                for name in (
                    "",
                    "style.css",
                    "app.js",
                    "common.js",
                    "board.js",
                    "catalog.js",
                    "settings.js",
                ):
                    async with client.get("/" + name) as response:
                        self.assertEqual(response.status, 200)
                        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
                        self.assertTrue(await response.read())
                self.assertFalse(self.path.exists())
            network.assert_not_called()

    async def test_origin_and_config_conflict(self):
        self.assertEqual((await self.client.get("/config.toml")).status, 404)
        self.assertEqual(
            (await self.client.get("/api/config", headers={"Host": "invalid.example"})).status, 403
        )
        self.assertEqual((await self.client.post("/api/runs", json={})).status, 403)
        self.assertEqual(
            (await self.client.post("/api/runs", json={}, headers={"Origin": "http://example.org"})).status,
            403,
        )
        self.assertEqual(
            (await self.client.post("/api/runs", data="{}", headers={"Origin": self.origin})).status, 415
        )
        error = await self.post("config", status=409, revision="old", action="remove", label="林同学")
        self.assertIn("Settings changed", error)
        for labels, reason in (
            ([], "Select an account"), (["林同学"], "no planned courses"),
            (["林同学", " 林同学"], "only once"), (["Missing"], "Account not found"),
        ):
            with self.subTest(labels=labels):
                self.assertIn(reason, await self.post("runs", status=400, labels=labels))
        self.assertEqual(await (await self.client.get("/api/config")).json(), self.config)
        self.assertEqual(self.submissions, {})
        async with self.client.get("/api/events") as events:
            self.assertIsNone((await self.event(events))["run"])

    async def test_discover_with_unsaved_or_stored_cookies_without_changing_config(self):
        before = self.config
        with patch.object(Registrar, "lessons") as lessons, patch.object(Registrar, "enrollments") as seats:
            tables = await self.post("tables", **COOKIES)
            self.assertEqual(tables, [
                {"profileId": "general", "name": "通识选修"},
                {"profileId": "major", "name": "专业选修"},
            ])
            self.assertEqual(await self.post("tables", previous="林同学"), tables)
            error = await self.post("tables", status=502, previous="林同学", JSESSIONID="expired")
            self.assertIn("Session expired", error)
            self.assertIn("JSESSIONID and SERVERNAME", await self.post("tables", status=502))
            lessons.assert_not_awaited()
            seats.assert_not_awaited()
        self.assertEqual(await (await self.client.get("/api/config")).json(), before)

    async def test_query_and_partial_failure(self):
        result = await self.post("catalog", label="林同学")
        tables = result["tables"]
        self.assertEqual({pid: [row["id"] for row in rows] for pid, rows in tables.items()}, {
            "general": ["g1", "g2", "g3", "g4", "g5", "g6"],
            "major": ["m1", "m2", "m3", "910001"],
        })
        self.assertEqual(result["term"], TERM)
        self.assertEqual(result["warnings"], [])
        ids = {row["id"] for rows in tables.values() for row in rows}
        self.assertEqual(set(result["counts"]), ids | {"990001"})
        self.assertEqual(result["counts"]["910001"], {"enrolled": 0, "limit": 60})
        self.assertEqual(result["counts"]["990001"], {"enrolled": 10, "limit": 30})
        self.assertEqual(result["counts"]["m3"], {"enrolled": None, "limit": None})
        self.assertEqual(result["counts"]["g2"], {"enrolled": 22, "limit": 40})
        error = await self.post("catalog", status=400, label="林同学", profileId="wrong")
        self.assertIn("Course table not found", error)
        await self.post("config", action="inquiry", account="林同学", semesterId="wrong")
        result = await self.post("catalog", label="林同学", profileId="general")
        self.assertEqual(result["tables"], {"general": tables["general"]})
        self.assertEqual(result["term"], TERM)
        self.assertEqual(self.config["inquiry"]["semesterId"], "wrong")
        warning, = result["warnings"]
        self.assertIn("Seat counts unavailable", warning)
        self.assertIn("HTTP 400", warning)
        self.assertEqual(result["counts"], {})
        self.assertEqual(self.submissions, {})

    async def test_table_http_error_preserves_catalog_and_retries_during_enrollment(self):
        activate = Registrar.activate
        calls = []

        async def fail_once(client, profile):
            calls.append(profile)
            if profile == "major" and calls.count(profile) == 1:
                check_response(500, "", 0, submitting=False)
            return await activate(client, profile)

        with patch.object(Registrar, "activate", fail_once):
            result = await self.post("catalog", label="林同学")
            self.assertEqual(calls, ["general", "major"])
            self.assertEqual(list(result["tables"]), ["general"])
            warning, = result["warnings"]
            self.assertIn("Table major", warning)
            self.assertIn("HTTP 500", warning)
            calls.clear()
            await self.post("config", action="plan", edits=[
                {"label": "林同学", "profileId": "major", "course_ids": ["m1"]}
            ])
            await self.post("runs", status=201, labels=["林同学"])
            async with self.client.get("/api/events") as events:
                course, = (await self.event(events, "finished"))["run"]["courses"]
        self.assertEqual(calls, ["major", "major"])
        self.assertEqual((course["id"], course["status"], course["attempts"]), ("m1", "selected", 1))
        self.assertEqual(course["receipts"], ["selected"])

    async def test_mixed_terms_leave_the_choice_to_the_user(self):
        pages = [f'<script id="qr_script" src="/count?projectId=1&semesterId={n}"></script>' for n in (1, 2)]
        with patch.object(Registrar, "activate", side_effect=pages):
            result = await self.post("catalog", label="林同学")
        self.assertIsNone(result["term"])
        self.assertEqual(list(result["tables"]), ["general", "major"])
        warning, = result["warnings"]
        self.assertIn("different terms", warning)

    async def test_single_table_and_seat_checks_return_the_whole_term(self):
        result = await self.post("catalog", label="陈同学", profileId="general")
        self.assertEqual(list(result["tables"]), ["general"])
        self.assertNotIn("enrolled", result["tables"]["general"][0])
        self.assertEqual(result["counts"]["m1"], {"enrolled": 55, "limit": 60})
        self.assertEqual(await self.post("check"), result["counts"])
        await self.post("config", action="inquiry", account="", semesterId="")
        with patch.object(Registrar, "enrollments") as lookup:
            result = await self.post("catalog", label="陈同学", profileId="general")
            self.assertEqual(result["term"], TERM)
            self.assertEqual(result["counts"], {})
            self.assertEqual(result["warnings"], [])
            lookup.assert_not_awaited()

    async def test_catalog_and_check_use_only_the_configured_account_for_counts(self):
        await self.post(
            "config", action="account", label="Seats", tables=[], JSESSIONID="expired", SERVERNAME="node"
        )
        await self.post("config", action="inquiry", account="Seats", **TERM)
        result = await self.post("catalog", label="陈同学", profileId="general")
        self.assertEqual(result["tables"]["general"][0]["teacher"], "沈清")
        self.assertEqual(result["counts"], {})
        warning, = result["warnings"]
        self.assertIn("Seat counts unavailable", warning)
        self.assertIn("Session expired", warning)
        error = await self.post("check", status=502)
        self.assertIn("Session expired", error)

    async def test_fallbacks_keep_all_titles_but_count_as_one_submission_goal(self):
        await self.post("catalog", label="林同学", profileId="general")
        ids = [["g4", "g2", "g1"]]
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "general", "course_ids": ids}
        ])
        view = await (await self.client.get("/api/config")).json()
        table = view["accounts"][0]["tables"][0]
        self.assertEqual(table["course_ids"], ids)
        self.assertEqual(set(table["details"]), set(ids[0]))
        await self.post("runs", status=201, labels=["林同学"])
        async with self.client.get("/api/events") as events:
            run = (await self.event(events, "finished"))["run"]
        group, = run["courses"]
        self.assertEqual((group["id"], group["status"]), ("g2", "selected"))
        self.assertEqual(group["attempts"], 11)
        self.assertEqual(group["previous"], [[10, "full"]])
        self.assertEqual(group["receipts"], ["full"] * 10 + ["selected"])
        self.assertEqual(self.submissions, {
            COOKIES["JSESSIONID"]: [("general", "g4:true:0")] * 10 + [("general", "g2:true:0")],
        })
        self.assertIn("general / g4: Course full. Trying g2 next", run["log"][-2])
        self.assertIn("general / g2  Enrolled", run["log"][-1])
        self.assertEqual(group["choices"][1]["teacher"], "周遥")
        counts = await self.post("check")
        self.assertEqual(counts["g1"]["enrolled"], 34)
        self.assertEqual(counts["g2"]["enrolled"], 23)

    async def test_first_confirmation_after_opening_completes_the_group(self):
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "major", "course_ids": [["910001", "m1"]]},
        ])
        await self.post("config", action="enrollment", maxAttempts=1)
        before = await self.post("check")
        closed = 3

        async def opening(request, handler):
            nonlocal closed
            if request.method == "POST" and (await request.post())["operator0"] == "910001:true:0":
                if closed:
                    closed -= 1
                    return web.Response(text="<table><tr><td>操作失败:当前选课不开放</td></tr></table>",
                                        content_type="text/html")
                response = await handler(request)
                response.text = batch_receipt("选课成功", ENROLLED, course="信号与系统[EE321.01]")
                return response
            return await handler(request)

        self.intercept = opening
        await self.post("runs", status=201, labels=["林同学"])
        async with self.client.get("/api/events") as events:
            group, = (await self.event(events, "finished"))["run"]["courses"]
        self.assertEqual((group["id"], group["status"], group["attempts"]), ("910001", "selected", 4))
        self.assertEqual(group["receipts"], ["closed", "closed", "closed", "selected"])
        self.assertEqual(group["previous"], [])
        self.assertEqual(self.submissions, {COOKIES["JSESSIONID"]: [("major", "910001:true:0")] * 4})
        self.assertEqual(await self.post("check"), {**before, "910001": {"enrolled": 1, "limit": 60}})

    async def test_compound_refusals_advance_the_saved_plan_through_the_web_api(self):
        label = "林同学"
        refusals = {
            "910001:true:0": (910001, "信号与系统[EE321.01]", CONFLICT),
            "m2:true:0": ("m2", "可再生能源并网技术[EE312.01]", NO_GROUP),
            "m3:true:0": ("m3", "电力电子技术[EE305.01]", CLASS_ONLY),
        }
        trace = []

        async def replay(request, handler):
            trace.append((request.method, request.path, dict(request.query)))
            if request.method == "POST":
                operator = (await request.post()).get("operator0")
                if operator in refusals:
                    lesson, course, reason = refusals[operator]
                    page = batch_receipt(reason, DECLINED, lesson_id=lesson, course=course, operation=PERCENT_LIMIT)
                    return web.Response(text=page, content_type="text/html")
            return await handler(request)

        self.intercept = replay
        tables = await self.post("tables", previous=label)
        self.assertEqual([row["profileId"] for row in tables], ["general", "major"])
        catalog = await self.post("catalog", label=label, profileId="major")
        self.assertEqual(catalog["warnings"], [])
        plan = ["910001", "m2", "m3", "m1"]
        await self.post("config", action="plan", edits=[
            {"label": label, "profileId": "major", "course_ids": [plan]},
        ])
        await self.post("config", action="enrollment", maxAttempts=2)
        job = await self.post("runs", status=201, labels=[label])
        async with self.client.get("/api/events") as events:
            run = (await self.event(events, "finished"))["run"]
        self.assertEqual(run["id"], job["id"])
        group, = run["courses"]
        self.assertEqual(group["receipts"], ["conflict", "rejected", "rejected", "selected"])
        self.assertEqual(group["previous"], [[1, "conflict"], [2, "rejected"], [3, "rejected"]])
        self.assertEqual((group["id"], group["status"], group["attempts"]), ("m1", "selected", 4))
        self.assertEqual([choice["no"] for choice in group["choices"]],
                         ["EE321.01", "EE312.01", "EE305.01", "EE301.01"])
        self.assertEqual(self.submissions, {
            COOKIES["JSESSIONID"]: [("major", f"{cid}:true:0") for cid in plan],
        })
        entry = ("GET", BASE + ".action", {})
        activate = ("GET", BASE + "!defaultPage.action", {"electionProfile.id": "major"})
        self.assertEqual(trace, [
            entry, ("GET", BASE + "!innerIndex.action", {"projectId": "1"}),
            entry, activate, ("GET", BASE + "!data.action", {"profileId": "major"}),
            ("GET", BASE + "!queryStdCount.action", TERM),
            entry, activate,
        ] + [("POST", BASE + "!batchOperator.action", {"profileId": "major"})] * 4)
        self.assertEqual(await self.post("check"), {**catalog["counts"], "m1": {"enrolled": 56, "limit": 60}})

    async def test_connection_loss_before_and_after_the_registrar_takes_a_seat(self):
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "general", "course_ids": [["g1", "g2"], ["g5", "g6"]]},
        ])
        before = await self.post("check")
        disconnect = {"g1:true:0", "g5:true:0"}

        async def interrupt(request, handler):
            if request.method == "POST":
                operator = (await request.post())["operator0"]
                if operator in disconnect:
                    disconnect.remove(operator)
                    if operator == "g5:true:0":
                        await handler(request)
                    request.transport.close()
                    return web.Response()
            return await handler(request)

        self.intercept = interrupt
        await self.post("runs", status=201, labels=["林同学"])
        async with self.client.get("/api/events") as events:
            run = (await self.event(events, "finished"))["run"]
        self.assertEqual(self.submissions, {COOKIES["JSESSIONID"]: [
            ("general", "g1:true:0"), ("general", "g5:true:0"),
            ("general", "g1:true:0"), ("general", "g5:true:0"),
        ]})
        self.assertEqual([
            (c["id"], c["attempts"], c["status"], c["receipts"], c["previous"]) for c in run["courses"]
        ], [
            ("g1", 2, "selected", ["network", "selected"], []),
            ("g5", 2, "already", ["network", "already"], []),
        ])
        self.assertEqual(await self.post("check"), {
            **before, "g1": {"enrolled": 35, "limit": 40}, "g5": {"enrolled": 25, "limit": 36},
        })

    async def test_lost_confirmation_then_named_duplicate_does_not_take_a_second_seat(self):
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "major", "course_ids": [["910001", "m1"]]},
        ])
        before = await self.post("check")
        held = False

        async def lose_confirmation(request, handler):
            nonlocal held
            response = await handler(request)
            if request.path == BASE + "!defaultPage.action":
                # Only a fresh table reflects the enrollment after the dropped response.
                elected = 'electedIds["l910001"] = true;' if held else ""
                response.text += f"<script>var electedIds = {{}}; {elected}</script>"
            if request.method == "POST" and (await request.post())["operator0"] == "910001:true:0":
                if not held:
                    held = True
                    request.transport.close()
                else:
                    response.text = batch_receipt("选课失败:你已经选过信号与系统", DECLINED,
                                                  course="信号与系统[EE321.01]")
            return response

        self.intercept = lose_confirmation
        await self.post("runs", status=201, labels=["林同学"])
        async with self.client.get("/api/events") as events:
            group, = (await self.event(events, "finished"))["run"]["courses"]
        self.assertEqual(await self.post("check"), {**before, "910001": {"enrolled": 1, "limit": 60}})
        self.assertEqual(self.submissions, {COOKIES["JSESSIONID"]: [("major", "910001:true:0")] * 2})
        self.assertEqual((group["id"], group["status"], group["attempts"]), ("910001", "already", 2))
        self.assertEqual(group["receipts"], ["network", "already"])
        self.assertEqual(group["previous"], [])

    async def test_unconfirmed_reply_after_enrollment_never_submits_an_alternative(self):
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "general", "course_ids": [["g1", "g2"], "g5"]}
        ])

        async def ambiguous(request, handler):
            response = await handler(request)
            if request.method == "POST" and (await request.post())["operator0"] == "g1:true:0":
                response.text = "未发现时间冲突"
            return response

        self.intercept = ambiguous
        await self.post("runs", status=201, labels=["林同学"])
        async with self.client.get("/api/events") as events:
            group, other = (await self.event(events, "finished"))["run"]["courses"]
        self.assertEqual((group["id"], group["status"], group["attempts"]), ("g1", "unknown", 1))
        self.assertEqual(group["receipts"], ["unknown"])
        self.assertEqual(group["previous"], [])
        self.assertEqual((other["id"], other["status"], other["receipts"]), ("g5", "selected", ["selected"]))
        self.assertEqual(self.submissions, {
            COOKIES["JSESSIONID"]: [("general", "g1:true:0"), ("general", "g5:true:0")],
        })
        counts = await self.post("check")
        self.assertEqual(counts["g1"]["enrolled"], 35)
        self.assertEqual(counts["g2"]["enrolled"], 22)

    async def test_rehearsal_checks_the_saved_plan_without_changing_or_submitting_it(self):
        label = "陈同学"
        before = await self.post("config", action="plan", edits=[
            {"label": label, "profileId": "general", "course_ids": [["g2", "g3"]]},
            {"label": "林同学", "profileId": "general", "course_ids": ["m1"]},
        ])
        counts = await self.post("check")
        with (
            patch.object(Registrar, "select") as submit,
            patch("shiep.rehearsal.random", side_effect=[0.1, 0.9]),
        ):
            result = await self.post("rehearsals", status=201, labels=[label, "林同学"])
            async with self.client.get("/api/events") as events:
                run = (await self.event(events, "finished"))["run"]
            submit.assert_not_awaited()
        self.assertTrue(run["rehearsal"])
        self.assertEqual(run["id"], result["id"])
        group, missing = run["courses"]
        self.assertEqual((group["label"], group["id"], group["status"], group["attempts"]),
                         (label, "g3", "verified", 2))
        self.assertEqual(group["receipts"], ["conflict", "verified"])
        self.assertEqual([c["teacher"] for c in group["choices"]], ["周遥", "陆川"])
        self.assertEqual(group["previous"], [[1, "conflict"]])
        self.assertEqual((missing["label"], missing["id"], missing["status"], missing["attempts"]),
                         ("林同学", "m1", "invalid", 0))
        self.assertEqual(missing["receipts"], [])
        self.assertTrue(missing["missing"])
        self.assertEqual(self.submissions, {})
        self.assertEqual(await self.post("check"), counts)
        self.assertEqual(await (await self.client.get("/api/config")).json(), before)
        await self.post("runs", status=409, labels=[label])
        await self.post("runs", status=201, labels=[label], previous=run["id"])
        async with self.client.get("/api/events") as events:
            live = (await self.event(events, "finished"))["run"]
        self.assertFalse(live["rehearsal"])
        course, = live["courses"]
        self.assertEqual((course["id"], course["status"]), ("g2", "selected"))
        self.assertEqual(course["receipts"], ["selected"])
        self.assertEqual(self.submissions, {ACCOUNTS[label]["JSESSIONID"]: [("general", "g2:true:0")]})

    async def test_rehearsal_request_cannot_be_mistaken_for_a_submission(self):
        label = "林同学"
        edit = {"label": label, "profileId": "general", "course_ids": ["g1"]}
        await self.post("config", action="plan", edits=[edit])
        with patch.object(Registrar, "request") as request:
            await self.post("runs", status=400, labels=[label], rehearsal=True)
            await self.post("runs", status=400, labels=[label], edits=[edit])
            await self.post("rehearsals", status=409, labels=[label], revision="stale")
            await self.post("rehearsals", status=400, labels=[label], edits=[edit])
            request.assert_not_awaited()
        async with self.client.get("/api/events") as events:
            self.assertIsNone((await self.event(events))["run"])

    async def test_stop_a_rehearsal_during_activation(self):
        label = "林同学"
        edit = {"label": label, "profileId": "major", "course_ids": ["m1"]}
        await self.post("config", action="plan", edits=[edit])
        active, release = asyncio.Event(), asyncio.Event()

        async def activate(client, profile):
            active.set()
            await release.wait()

        with patch.object(Registrar, "activate", activate), patch.object(Registrar, "lessons") as lessons:
            result = await self.post("rehearsals", status=201, labels=[label])
            try:
                async with asyncio.timeout(2):
                    await active.wait()
                await self.post("runs", status=409, labels=[label], previous=result["id"])
                await self.post(f"runs/{result['id']}/stop")
            finally:
                release.set()
            async with self.client.get("/api/events") as events:
                stopped = (await self.event(events, "stopped"))["run"]
            lessons.assert_not_awaited()
        self.assertTrue(stopped["rehearsal"])
        course, = stopped["courses"]
        self.assertEqual((course["status"], course["attempts"]), ("stopped", 0))

    async def test_multi_account_run_retry_reconnect_and_repeat(self):
        await self.post("catalog", label="林同学")
        await self.post(
            "config",
            action="plan",
            edits=[
                {"label": "林同学", "profileId": "general", "course_ids": ["g1", "g3", "g4"]},
                {"label": "林同学", "profileId": "major", "course_ids": ["m1"]},
                {"label": "陈同学", "profileId": "general", "course_ids": ["g1"]},
            ],
        )
        labels = ["林同学", "陈同学"]
        async with self.client.get("/api/events") as events:
            self.assertIsNone((await self.event(events))["run"])
            run = await self.post("runs", status=201, labels=labels)
            await self.post("runs", status=409, labels=labels)
            await self.post("config", status=409, action="remove", label="陈同学")
            initial = (await self.event(events, "running"))["run"]
            self.assertEqual(initial["id"], run["id"])
            update = await self.event(events)
            self.assertEqual(update["runId"], run["id"])
            index = update["index"]
            self.assertIn(index, range(len(initial["courses"])))
            change = update["patch"]
            self.assertEqual(change["id"], initial["courses"][index]["id"])
            self.assertEqual((change["status"], change["attempts"], change["receipts"]), ("sending", 1, []))
        async with self.client.get("/api/events") as events:
            final = (await self.event(events, "finished"))["run"]
        self.assertEqual(final["id"], run["id"])
        courses = final["courses"]
        self.assertEqual([
            (c["label"], c["profileId"], c["id"], c["status"], c["attempts"], c["receipts"])
            for c in courses
        ], [
            ("林同学", "general", "g1", "selected", 1, ["selected"]),
            ("林同学", "major", "m1", "selected", 1, ["selected"]),
            ("林同学", "general", "g3", "selected", 2, ["unavailable", "selected"]),
            ("林同学", "general", "g4", "full", 10, ["full"] * 10),
            ("陈同学", "general", "g1", "selected", 1, ["selected"]),
        ])
        self.assertEqual(self.submissions, {
            COOKIES["JSESSIONID"]: [
                ("general", "g1:true:0"), ("major", "m1:true:0"),
                ("general", "g3:true:0"), ("general", "g4:true:0"), ("general", "g3:true:0"),
            ] + [("general", "g4:true:0")] * 9,
            ACCOUNTS["陈同学"]["JSESSIONID"]: [("general", "g1:true:0")],
        })
        self.assertEqual(courses[0]["teacher"], "沈清")
        self.assertEqual(courses[0]["no"], "GE101.01")
        self.assertEqual(courses[0]["type"], "人文艺术")
        self.assertNotIn("enrolled", courses[0])
        self.assertEqual((await self.post("check"))["g1"]["enrolled"], 36)
        await self.post("runs", status=409, labels=labels)
        await self.post("runs", status=201, labels=["陈同学"], previous=run["id"])
        async with self.client.get("/api/events") as events:
            again = (await self.event(events, "finished"))["run"]
        self.assertNotEqual(again["id"], run["id"])
        course, = again["courses"]
        self.assertEqual((course["label"], course["id"], course["status"], course["attempts"]),
                         ("陈同学", "g1", "already", 1))
        self.assertEqual(course["receipts"], ["already"])
        self.assertEqual((await self.post("check"))["g1"]["enrolled"], 36)

    async def test_transient_failure_does_not_consume_a_seat(self):
        self.random.return_value = 0
        await self.post(
            "config",
            action="plan",
            edits=[{"label": "林同学", "profileId": "general", "course_ids": ["g2"]}],
        )
        with patch.object(Selection, "wait", AsyncMock(return_value=True)):
            await self.post("runs", status=201, labels=["林同学"])
            async with self.client.get("/api/events") as events:
                run = (await self.event(events, "finished"))["run"]
        course, = run["courses"]
        self.assertEqual((course["id"], course["status"], course["attempts"]), ("g2", "selected", 2))
        self.assertEqual(course["receipts"], ["unavailable", "selected"])
        self.assertEqual((await self.post("check"))["g2"]["enrolled"], 23)

    async def test_saved_attempt_limit_applies_to_the_next_run(self):
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "general", "course_ids": [["g4", "g2"]]}
        ])
        self.assertEqual(self.config["maxAttempts"], 10)
        await self.post("config", action="enrollment", maxAttempts=0, status=400)
        await self.post("config", action="enrollment", maxAttempts=2)
        self.assertEqual((await (await self.client.get("/api/config")).json())["maxAttempts"], 2)
        await self.post("runs", status=201, labels=["林同学"])
        async with self.client.get("/api/events") as events:
            group, = (await self.event(events, "finished"))["run"]["courses"]
        self.assertEqual(group["receipts"], ["full", "full", "selected"])
        self.assertEqual((group["id"], group["status"], group["attempts"]), ("g2", "selected", 3))
        self.assertEqual(group["previous"], [[2, "full"]])

    async def test_releases_one_seat_shared_by_both_accounts(self):
        labels = ["林同学", "陈同学"]
        await self.post(
            "config",
            action="plan",
            edits=[{"label": label, "profileId": "major", "course_ids": ["m2"]} for label in labels],
        )
        with patch("simulator.server.uniform", return_value=0):
            await self.post("runs", status=201, labels=labels[:1])
            async with self.client.get("/api/events") as events:
                first = (await self.event(events, "finished"))["run"]
            winner, = first["courses"]
            self.assertEqual((winner["label"], winner["status"], winner["attempts"]), ("林同学", "selected", 2))
            self.assertEqual(winner["receipts"], ["full", "selected"])
            self.assertEqual((await self.post("check"))["m2"]["enrolled"], 40)
            await self.post("runs", status=201, labels=labels, previous=first["id"])
            async with self.client.get("/api/events") as events:
                second = (await self.event(events, "finished"))["run"]
            self.assertEqual([(c["label"], c["status"], c["attempts"], c["receipts"]) for c in second["courses"]], [
                ("林同学", "already", 1, ["already"]), ("陈同学", "full", 10, ["full"] * 10),
            ])
            self.assertEqual((await self.post("check"))["m2"]["enrolled"], 40)

    async def test_stop_interrupts_endless_wait(self):
        # Keep the retry pending until the stop request even on a slow test runner.
        self.enterContext(patch("shiep.selection.ACCOUNT_GAP", 60))
        await self.post(
            "config",
            action="plan",
            edits=[
                {"label": "林同学", "profileId": "general", "course_ids": ["g4"]},
            ],
        )
        run = await self.post("runs", status=201, labels=["林同学"], endless=True)
        async with self.client.get("/api/events") as events:
            async with asyncio.timeout(3):
                while True:
                    data = await self.event(events)
                    item = data["patch"] if "patch" in data else data["run"]["courses"][0]
                    if item["status"] == "retry":
                        break
            await self.post("runs/stale/stop", status=404)
            await self.post(f"runs/{run['id']}/stop")
            stopped = (await self.event(events, "stopped"))["run"]
        course, = stopped["courses"]
        self.assertEqual((course["id"], course["status"], course["attempts"]), ("g4", "stopped", 1))
        self.assertEqual(course["receipts"], ["full"])
        self.assertEqual(self.submissions, {COOKIES["JSESSIONID"]: [("general", "g4:true:0")]})

    async def test_personal_titles_never_cross_accounts_or_depend_on_inquiry(self):
        await self.post("catalog", status=400, label=None)
        await self.post("catalog", label="林同学")
        view = await self.post(
            "config",
            action="plan",
            edits=[{"label": "陈同学", "profileId": "general", "course_ids": ["g2"]}],
        )
        self.assertEqual(view["accounts"][1]["tables"][0]["details"], {})
        await self.post("catalog", label="陈同学", profileId="general")
        await self.post("config", action="inquiry", account="", semesterId="next")
        view = await (await self.client.get("/api/config")).json()
        course = view["accounts"][1]["tables"][0]["details"]["g2"]
        self.assertEqual(course["teacher"], "周遥")
        self.assertEqual(course["no"], "GE101.02")
        self.assertEqual(course["type"], "人文艺术")
        self.assertNotIn("demo-student", json.dumps(view))
        await self.post("check", status=502)
        await self.post("runs", status=201, labels=["陈同学"])
        async with self.client.get("/api/events") as events:
            result = (await self.event(events, "finished"))["run"]
        self.assertEqual(result["courses"][0]["name"], "建筑与城市阅读")
        self.assertEqual(result["courses"][0]["status"], "selected")

    async def test_one_term_request_per_action_with_a_tableless_account(self):
        await self.post("config", action="account", previous="林同学", label="Seats", tables=[])
        calls = []
        request = Registrar.request

        async def record(client, suffix, **options):
            calls.append((client.user["label"], suffix))
            return await request(client, suffix, **options)

        with patch.object(Registrar, "request", record):
            await self.post("catalog", status=400, label="Seats")
            result = await self.post("catalog", label="陈同学")
            self.assertEqual(result["counts"]["g1"]["enrolled"], 34)
            self.assertEqual(calls, [
                ("陈同学", ".action"),
                ("陈同学", "!defaultPage.action"), ("陈同学", "!data.action"),
                ("陈同学", "!defaultPage.action"), ("陈同学", "!data.action"),
                ("Seats", "!queryStdCount.action"),
            ])
            calls.clear()
            await self.post("check")
            self.assertEqual(calls, [("Seats", "!queryStdCount.action")])
            calls.clear()
            await self.post("validate")
            self.assertCountEqual(calls, [("Seats", ".action"), ("陈同学", ".action")])

    async def test_new_cookies_invalidate_titles_only_for_the_edited_account(self):
        labels = ("林同学", "陈同学")
        for label in labels:
            await self.post("catalog", label=label, profileId="general")
        await self.post(
            "config",
            action="plan",
            edits=[{"label": label, "profileId": "general", "course_ids": ["g1"]} for label in labels],
        )
        await self.post(
            "config",
            action="account",
            previous="林同学",
            label="林同学",
            JSESSIONID="new-session",
            tables=[{"profileId": "general"}],
        )
        view = await (await self.client.get("/api/config")).json()
        first, second = view["accounts"]
        self.assertEqual(first["tables"][0]["details"], {})
        self.assertEqual(second["tables"][0]["details"]["g1"]["teacher"], "沈清")

    async def test_long_run_keeps_total_attempts_and_bounds_history(self):
        await self.post(
            "config",
            action="plan",
            edits=[{"label": "林同学", "profileId": "general", "course_ids": ["g4"]}],
        )
        attempts = LOG_LIMIT + 30
        replies = [EamsError("full", f"已满 #{i}") for i in range(1, attempts)] + [("selected", "选课成功")]
        with (
            patch.object(Selection, "wait", AsyncMock(return_value=True)),
            patch.object(Registrar, "select", side_effect=replies),
        ):
            await self.post("runs", status=201, labels=["林同学"], endless=True)
            async with self.client.get("/api/events") as events:
                run = (await self.event(events, "finished"))["run"]
        self.assertEqual(len(run["log"]), LOG_LIMIT)
        self.assertIn(f"已满 #{attempts - LOG_LIMIT + 1}.", run["log"][0])
        self.assertIn("g4  选课成功", run["log"][-1])
        course, = run["courses"]
        self.assertEqual((course["id"], course["status"]), ("g4", "selected"))
        self.assertEqual(course["attempts"], attempts)
        self.assertEqual(course["receipts"], ["full"] * 23 + ["selected"])
