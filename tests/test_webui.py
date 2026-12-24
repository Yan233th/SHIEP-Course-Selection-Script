import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from shiep.config import write_config
from shiep.eams import EamsError, Registrar
from shiep.selection import Selection
from shiep.webui.app import make_app
from shiep.webui.runs import LOG_LIMIT
from simulator.server import COOKIES, TERM, make_target, sample_config


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "config.toml"
        self.random = self.enterContext(patch("simulator.server.random", return_value=0.5))
        target = await self.enterAsyncContext(TestServer(make_target()))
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
        self.assertEqual([row["status"] for row in results], ["valid", "valid"])
        await self.post(
            "config",
            action="account",
            label="A",
            tables=[{"profileId": "general"}],
            JSESSIONID="wrong",
            SERVERNAME="wrong",
        )
        self.assertEqual((await self.post("validate", label="A"))[0]["status"], "expired")
        await self.post("catalog", status=502, label="A")

    async def test_proxy_settings_never_proxy_loopback(self):
        form = dict(action="network")
        await self.post("config", status=400, **form, useProxy=True)
        await self.post("config", **form, useProxy=True, proxy="http://localhost:9999")
        view = await (await self.client.get("/api/config")).json()
        self.assertTrue(view["useProxy"] and view["hasProxy"])
        with patch("shiep.eams.ProxyConnector.from_url", side_effect=AssertionError("unexpected proxy")):
            self.assertEqual((await self.post("validate", label="林同学"))[0]["status"], "valid")
            catalog = await self.post("catalog", label="林同学", profileId="general")
            self.assertEqual(len(catalog["tables"]["general"]), 6)
        await self.post("config", **form, useProxy=False)
        self.assertFalse(self.config["useProxy"])
        self.assertTrue(self.config["hasProxy"])
        await self.post("config", **form, useProxy=True)
        self.assertTrue(self.config["useProxy"])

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

    async def test_switch_server_requires_confirmation_and_detaches_credentials(self):
        await self.post("catalog", label="林同学", profileId="general")
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "general", "course_ids": ["g1"]},
        ])
        form = dict(action="network", useProxy=False)
        unchanged = await self.post("config", **form, origin=self.server + "/")
        self.assertTrue(unchanged["hasCookies"])
        self.assertIn("g1", unchanged["accounts"][0]["tables"][0]["details"])
        await self.post("config", **form, status=400, origin="https://other.example")
        view = await self.post("config", **form, origin="https://other.example", clearCookies=True)
        self.assertEqual(view["origin"], "https://other.example")
        self.assertFalse(view["hasCookies"])
        self.assertFalse(any(a["configured"] for a in view["accounts"]))
        table = view["accounts"][0]["tables"][0]
        self.assertEqual(table["course_ids"], ["g1"])
        self.assertEqual(table["details"], {})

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
            useProxy=True,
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
        await self.post("config", status=409, revision="old", action="remove", label="林同学")
        await self.post("runs", status=400, labels=[])
        await self.post("runs", status=400, labels=["林同学"])
        await self.post("runs", status=400, labels=["林同学", " 林同学"])

    async def test_discover_with_unsaved_or_stored_cookies_without_changing_config(self):
        before = self.config
        with patch.object(Registrar, "lessons") as lessons, patch.object(Registrar, "enrollments") as seats:
            tables = await self.post("tables", **COOKIES)
            self.assertEqual(tables, [
                {"profileId": "general", "name": "通识选修"},
                {"profileId": "major", "name": "专业选修"},
            ])
            self.assertEqual(await self.post("tables", previous="林同学"), tables)
            await self.post("tables", status=502, previous="林同学", JSESSIONID="expired")
            await self.post("tables", status=502)
            lessons.assert_not_awaited()
            seats.assert_not_awaited()
        self.assertEqual(await (await self.client.get("/api/config")).json(), before)

    async def test_query_and_partial_failure(self):
        result = await self.post("catalog", label="林同学")
        self.assertEqual([len(rows) for rows in result["tables"].values()], [6, 3])
        self.assertIsNone(result["counts"]["m3"]["limit"])
        self.assertEqual(result["counts"]["g2"]["enrolled"], 22)
        await self.post("catalog", status=400, label="林同学", profileId="wrong")
        await self.post("config", action="inquiry", account="林同学", semesterId="wrong")
        result = await self.post("catalog", label="林同学", profileId="general")
        self.assertEqual(len(result["tables"]["general"]), 6)
        self.assertEqual(result["term"], TERM)
        self.assertEqual(self.config["inquiry"]["semesterId"], "wrong")
        self.assertTrue(result["warnings"])
        self.assertEqual(result["counts"], {})

    async def test_mixed_terms_leave_the_choice_to_the_user(self):
        pages = [f'<script id="qr_script" src="/count?projectId=1&semesterId={n}"></script>' for n in (1, 2)]
        with patch.object(Registrar, "activate", side_effect=pages):
            result = await self.post("catalog", label="林同学")
        self.assertIsNone(result["term"])
        self.assertEqual(len(result["tables"]), 2)
        self.assertIn("different terms", result["warnings"][0])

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
        self.assertIn("Session expired", result["warnings"][0])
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
        self.assertEqual(group["previous"], [[1, "full"]])
        self.assertEqual(group["receipts"], ["full", "selected"])
        self.assertIn("general / g4: Course full. Trying g2 next", run["log"][0])
        self.assertIn("general / g2  Enrolled", run["log"][1])
        self.assertEqual(group["choices"][1]["teacher"], "周遥")
        counts = await self.post("check")
        self.assertEqual(counts["g1"]["enrolled"], 34)
        self.assertEqual(counts["g2"]["enrolled"], 23)

    async def test_unconfirmed_reply_after_enrollment_never_submits_an_alternative(self):
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "general", "course_ids": [["g1", "g2"]]}
        ])
        request = Registrar.request

        async def ambiguous(client, suffix, **options):
            response = await request(client, suffix, **options)
            if suffix == "!batchOperator.action":
                return "未发现时间冲突"
            return response

        with patch.object(Registrar, "request", ambiguous):
            await self.post("runs", status=201, labels=["林同学"])
            async with self.client.get("/api/events") as events:
                run = (await self.event(events, "finished"))["run"]
                group, = run["courses"]
        self.assertEqual((group["id"], group["status"], group["attempts"]), ("g1", "unknown", 1))
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "general", "course_ids": [["g2", "g1"]]}
        ])
        await self.post("runs", status=201, labels=["林同学"], previous=run["id"])
        async with self.client.get("/api/events") as events:
            held, = (await self.event(events, "finished"))["run"]["courses"]
        self.assertEqual((held["id"], held["status"], held["attempts"]), ("g1", "unknown", 0))
        counts = await self.post("check")
        self.assertEqual(counts["g1"]["enrolled"], 35)
        self.assertEqual(counts["g2"]["enrolled"], 22)

    async def test_reopened_first_choice_cannot_displace_a_successful_fallback(self):
        await self.post("config", action="plan", edits=[
            {"label": label, "profileId": "major", "course_ids": [["m2", "m1"]]}
            for label in ("林同学", "陈同学")
        ])
        with patch("simulator.server.uniform", return_value=0):
            await self.post("runs", status=201, labels=["林同学"])
            async with self.client.get("/api/events") as events:
                first = (await self.event(events, "finished"))["run"]
        self.assertEqual(first["courses"][0]["receipts"], ["full", "selected"])
        self.assertEqual((await self.post("check"))["m2"]["enrolled"], 39)
        await self.post("runs", status=201, labels=["林同学"], previous=first["id"], endless=True)
        async with self.client.get("/api/events") as events:
            second = (await self.event(events, "finished"))["run"]
        held, = second["courses"]
        self.assertEqual((held["id"], held["status"]), ("m1", "recorded"))
        self.assertEqual((held["attempts"], held["receipts"], held["previous"]), (0, [], []))
        counts = await self.post("check")
        self.assertEqual((counts["m2"]["enrolled"], counts["m1"]["enrolled"]), (39, 56))
        await self.post("runs", status=201, labels=["陈同学"], previous=second["id"])
        async with self.client.get("/api/events") as events:
            other, = (await self.event(events, "finished"))["run"]["courses"]
        self.assertEqual((other["id"], other["status"]), ("m2", "selected"))

    async def test_clear_only_a_verified_record_without_contacting_the_registrar(self):
        await self.post("config", action="plan", edits=[
            {"label": "林同学", "profileId": "general", "course_ids": [["g1", "g2"], "g5"]},
        ])
        with patch.object(Registrar, "select", side_effect=[EamsError("unknown", "timeout"), ("selected", "ok")]):
            await self.post("runs", status=201, labels=["林同学"])
            async with self.client.get("/api/events") as events:
                run = (await self.event(events, "finished"))["run"]
        with patch.object(Registrar, "request") as request:
            records = await self.post("records")
            self.assertEqual(records["林同学"]["general"], {"g1": "unknown", "g5": "enrolled"})
            self.assertEqual(records["陈同学"]["general"], {})
            entry = dict(label="林同学", profileId="general", id="g1", outcome="unknown")
            await self.post("records/clear", status=400, **entry)
            await self.post("records/clear", status=409, **{**entry, "outcome": "enrolled"}, verifiedAbsent=True)
            await self.post("records/clear", status=409, **entry, verifiedAbsent=True, revision="old")
            self.assertEqual(await self.post("records"), records)
            await self.post("records/clear", **entry, verifiedAbsent=True)
            self.assertEqual((await self.post("records"))["林同学"]["general"], {"g5": "enrolled"})
            self.assertEqual(await (await self.client.get("/api/config")).json(), self.config)
            request.assert_not_called()
        await self.post("runs", status=201, labels=["林同学"], previous=run["id"])
        async with self.client.get("/api/events") as events:
            result = (await self.event(events, "finished"))["run"]
        self.assertEqual(result["courses"][0]["receipts"], ["selected"])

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
            await self.post("records/clear", status=409)
            await self.post("config", status=409, action="remove", label="陈同学")
            await self.event(events, "running")
            self.assertIn("patch", await self.event(events))
        async with self.client.get("/api/events") as events:
            final = (await self.event(events, "finished"))["run"]
        self.assertEqual(final["id"], run["id"])
        courses = final["courses"]
        self.assertEqual(
            [c["status"] for c in courses], ["selected", "selected", "selected", "full", "selected"]
        )
        self.assertEqual(courses[2]["receipts"], ["unavailable", "selected"])
        self.assertEqual(courses[0]["teacher"], "沈清")
        self.assertEqual(courses[0]["no"], "GE101.01")
        self.assertEqual(courses[0]["type"], "人文艺术")
        self.assertNotIn("enrolled", courses[0])
        self.assertEqual((await self.post("check"))["g1"]["enrolled"], 36)
        await self.post("runs", status=409, labels=labels)
        await self.post("runs", status=201, labels=["陈同学"], previous=run["id"])
        async with self.client.get("/api/events") as events:
            again = (await self.event(events, "finished"))["run"]
        self.assertEqual(again["courses"][0]["status"], "already")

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
        self.assertEqual(run["courses"][0]["receipts"], ["unavailable", "selected"])
        self.assertEqual((await self.post("check"))["g2"]["enrolled"], 23)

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
            self.assertEqual(first["courses"][0]["status"], "full")
            self.assertEqual((await self.post("check"))["m2"]["enrolled"], 39)
            await self.post("runs", status=201, labels=labels, previous=first["id"])
            async with self.client.get("/api/events") as events:
                second = (await self.event(events, "finished"))["run"]
            self.assertCountEqual([c["status"] for c in second["courses"]], ["selected", "full"])
            self.assertEqual((await self.post("check"))["m2"]["enrolled"], 40)

    async def test_stop_interrupts_endless_wait(self):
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
        self.assertEqual(stopped["courses"][0]["receipts"], ["full"])
        self.assertEqual(stopped["courses"][0]["status"], "stopped")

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
        self.assertFalse(first["tables"][0]["details"])
        self.assertEqual(second["tables"][0]["details"]["g1"]["teacher"], "沈清")

    async def test_long_run_keeps_total_attempts_and_bounds_history(self):
        await self.post(
            "config",
            action="plan",
            edits=[{"label": "林同学", "profileId": "general", "course_ids": ["g4"]}],
        )
        attempts = LOG_LIMIT + 30
        replies = [EamsError("full", "已满") for _ in range(attempts - 1)] + [("selected", "选课成功")]
        with (
            patch.object(Selection, "wait", AsyncMock(return_value=True)),
            patch.object(Registrar, "select", side_effect=replies),
        ):
            await self.post("runs", status=201, labels=["林同学"], endless=True)
            async with self.client.get("/api/events") as events:
                run = (await self.event(events, "finished"))["run"]
        self.assertEqual(len(run["log"]), LOG_LIMIT)
        course = run["courses"][0]
        self.assertEqual(course["attempts"], attempts)
        self.assertEqual(len(course["receipts"]), 24)
        self.assertEqual(course["receipts"][-1], "selected")
