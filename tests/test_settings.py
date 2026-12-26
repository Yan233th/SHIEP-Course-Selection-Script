import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from shiep.config import ConfigError, parse_config, write_config
from shiep.webui.settings import Settings, StaleConfig


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "config.toml"
        self.settings = Settings(self.path)

    def save(self, **data):
        return self.settings.save({**data, "revision": self.settings.read()[1]["revision"]})

    def create(self):
        return self.save(
            action="account",
            label="A",
            JSESSIONID="session-secret",
            SERVERNAME="node-secret",
            tables=[{"profileId": "10", "name": "通识"}, {"profileId": "11"}],
        )

    def test_initial_setup_and_partial_cookie_update(self):
        view = self.create()
        self.assertNotIn("secret", json.dumps(view))
        self.assertTrue(view["accounts"][0]["configured"])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        updated = self.save(
            action="account",
            label="B",
            previous="A",
            tables=[{"profileId": "10"}],
            JSESSIONID="updated",
            SERVERNAME="",
        )
        self.assertNotIn("updated", json.dumps(updated))
        self.assertNotIn("node-secret", json.dumps(updated))
        self.assertEqual(updated, self.settings.read()[1])
        user, = tomllib.loads(self.path.read_text())["USER_CONFIGS"]
        self.assertEqual(user["label"], "B")
        self.assertEqual(user["cookies"], {"JSESSIONID": "updated", "SERVERNAME": "node-secret"})

    def test_conflict_does_not_overwrite(self):
        old = self.create()
        self.save(
            action="network",
            proxy="socks5://secret:password@localhost:8080",
        )
        self.assertNotIn("secret", json.dumps(self.settings.read()[1]))
        before = self.path.read_bytes()
        with self.assertRaises(StaleConfig):
            self.settings.save({"revision": old["revision"], "action": "remove", "label": "A"})
        self.assertEqual(self.path.read_bytes(), before)

    def test_enrollment_limit_is_optional_and_saved_as_an_integer(self):
        view = self.create()
        self.assertEqual(view["maxAttempts"], 10)
        before = self.settings.read()[0]
        self.assertNotIn("MAX_ATTEMPTS", before)
        self.assertEqual(self.save(action="enrollment", maxAttempts=2)["maxAttempts"], 2)
        self.assertEqual(self.settings.read()[0], {**before, "MAX_ATTEMPTS": 2})
        saved = self.path.read_bytes()
        for value in (None, 0, -1, True, 2.5, "2"):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, "MAX_ATTEMPTS"):
                self.save(action="enrollment", maxAttempts=value)
            self.assertEqual(self.path.read_bytes(), saved)

    def test_tables_are_optional_but_removing_plans_requires_confirmation(self):
        view = self.save(action="account", label="A", tables=[])
        self.assertEqual(view["accounts"][0]["tables"], [])
        edit = dict(action="account", previous="A", label="A")
        self.save(**edit, tables=[{"profileId": "10"}])
        self.save(action="plan", edits=[{"label": "A", "profileId": "10", "course_ids": ["x"]}])
        before = self.path.read_bytes()
        for data, reason in (({}, "list of course tables"), ({"tables": []}, "Confirm removal")):
            with self.subTest(data=data), self.assertRaisesRegex(ConfigError, reason):
                self.save(**edit, **data)
            self.assertEqual(self.path.read_bytes(), before)
        view = self.save(**edit, tables=[], confirmRemoval=True)
        self.assertEqual(view["accounts"][0]["tables"], [])
        self.assertEqual(tomllib.loads(self.path.read_text())["USER_CONFIGS"][0]["tables"], [])

    def test_invalid_file_and_failed_replace(self):
        self.path.write_text("this is invalid TOML")
        with self.assertRaises(ConfigError) as caught:
            self.create()
        self.assertIsInstance(caught.exception.__cause__, tomllib.TOMLDecodeError)
        self.assertEqual(self.path.read_text(), "this is invalid TOML")
        self.path.write_text("existing = true")
        failure = OSError("cannot replace")
        with patch("shiep.config.os.replace", side_effect=failure) as replace:
            with self.assertRaises(ConfigError) as caught:
                self.create()
        self.assertIs(caught.exception.__cause__, failure)
        replace.assert_called_once()
        self.assertEqual(replace.call_args.args[1], self.path)
        self.assertEqual(self.path.read_text(), "existing = true")
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_proxy_address_controls_routing(self):
        form = dict(action="network")
        for address in (None, "bad", "socks5://a b:1080", "http://localhost:70000", "http://localhost"):
            reason = "required fields" if address is None else "proxy address"
            with self.subTest(address=address), self.assertRaisesRegex(ConfigError, reason):
                self.save(**form, proxy=address)
            self.assertFalse(self.path.exists())
        address = "socks5://127.0.0.1:1080"
        write_config(self.path, {"USE_PROXY": False, "proxies": {"all": address}})
        self.assertEqual(self.settings.read()[1]["proxy"], "")
        self.assertEqual(self.save(**form, proxy=address)["proxy"], address)
        config, _ = self.settings.read()
        self.assertTrue(config["USE_PROXY"])
        self.assertNotIn("EAMS_ORIGIN", config)
        self.assertEqual(config["proxies"]["all"], address)
        self.assertEqual(self.save(**form, proxy="  ")["proxy"], "")
        config, _ = self.settings.read()
        self.assertFalse(config["USE_PROXY"])
        self.assertEqual(config["proxies"]["all"], "")

    def test_proxy_login_stays_private_and_only_on_the_same_address(self):
        address = "socks5h://user:proxy-secret@[::1]:1080"
        view = self.save(action="network", proxy=address)
        self.assertEqual(view["proxy"], "socks5h://[::1]:1080")
        self.assertNotIn("proxy-secret", json.dumps(view))
        self.save(action="network", proxy=view["proxy"])
        self.assertEqual(self.settings.read()[0]["proxies"]["all"], address)
        self.save(action="network", proxy="http://localhost:8080")
        self.assertEqual(self.settings.read()[0]["proxies"]["all"], "http://localhost:8080")

    def test_plan_preserves_unrelated_fields_and_symlink(self):
        target = self.root / "real.toml"
        write_config(
            target,
            {
                "version": 42,
                "USER_CONFIGS": [
                    {"label": "A", "tables": [{"profileId": 10, "custom": True, "course_ids": [3]}]}
                ],
                "INQUIRY_USER_DATA": {"profileId": "123", "cookies": {"JSESSIONID": "private"}},
            },
        )
        self.path.symlink_to(target)
        edits = [{"label": "A", "profileId": "10", "course_ids": ["7", "8"]}]
        view = self.save(action="plan", edits=edits)
        self.assertEqual(view["inquiry"]["account"], "Inquiry")
        self.assertEqual(view["accounts"][1]["tables"][0]["profileId"], "123")
        self.assertTrue(self.path.is_symlink())
        saved = self.settings.read()[0]
        self.assertEqual(saved["version"], 42)
        self.assertEqual(
            saved["USER_CONFIGS"][0]["tables"][0],
            {"profileId": 10, "custom": True, "course_ids": ["7", "8"]},
        )
        before = target.read_bytes()
        with self.assertRaisesRegex(ConfigError, "Confirm removal"):
            self.save(action="account", previous="A", label="A", tables=[{"profileId": "11"}])
        self.assertEqual(target.read_bytes(), before)

    def test_bad_plan_is_atomic(self):
        self.create()
        before = self.path.read_bytes()

        def edit_both(plan):
            return self.save(action="plan", edits=[
                {"label": "A", "profileId": "10", "course_ids": ["first"]},
                {"label": "A", "profileId": "11", "course_ids": plan},
            ])

        for bad, reason in (
            (["x", "x"], "only once"), (["\na"], "Invalid ID"), (["id:true:0"], "Invalid ID"),
            ([{}], "Invalid ID"), ("123", "list of course IDs"), ([[]], "at least two choices"),
            ([["x"]], "at least two choices"), ([["x", ["y", "z"]]], "Invalid ID"),
            (["1", [1, 2]], "only once"), ([["a", "b"], ["c", "a"]], "only once"),
            ([["a", "a"]], "Duplicate ID"),
        ):
            with self.subTest(plan=bad):
                with self.assertRaisesRegex(ConfigError, reason):
                    edit_both(bad)
                self.assertEqual(self.path.read_bytes(), before)

        view = edit_both([[1, "2"], "3"])
        saved = tomllib.loads(self.path.read_text())["USER_CONFIGS"][0]["tables"]
        for tables in (saved, view["accounts"][0]["tables"]):
            self.assertEqual([(t["profileId"], t["course_ids"]) for t in tables], [
                ("10", ["first"]), ("11", [["1", "2"], "3"]),
            ])

    def test_invalid_stored_ids_are_rejected_by_both_interfaces(self):
        for table in (
            {"profileId": "bad:id"},
            {"profileId": "10", "course_ids": ["123，456"]},
            {"profileId": 10, "course_ids": ["123", "456:"]},
            {"profileId": "10", "course_ids": [True]},
        ):
            with self.subTest(table=table):
                write_config(self.path, {"USER_CONFIGS": [{"label": "A", "tables": [table]}]})
                before = self.path.read_bytes()
                with self.assertRaisesRegex(ConfigError, "Invalid ID"):
                    parse_config(before)
                with self.assertRaisesRegex(ConfigError, "Invalid ID"):
                    self.settings.read()
                self.assertEqual(self.path.read_bytes(), before)

    def test_inquiry_tracks_renames_and_clears_only_the_reference_on_delete(self):
        self.assertEqual(self.create()["inquiry"], {"account": "", "projectId": "1", "semesterId": ""})
        self.save(action="account", label="Seats", tables=[])
        self.save(action="inquiry", account="Seats", projectId="7", semesterId="384")
        renamed = self.save(action="account", previous="Seats", label="New", tables=[])
        self.assertEqual(renamed["inquiry"]["account"], "New")
        self.save(action="network", proxy="")
        self.assertEqual(self.settings.read()[1]["inquiry"], renamed["inquiry"])
        view = self.save(action="remove", label="New")
        self.assertEqual(view["inquiry"], {"account": "", "projectId": "7", "semesterId": "384"})
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ConfigError, "Account not found"):
            self.save(action="inquiry", account="Missing", semesterId="384")
        self.assertEqual(self.path.read_bytes(), before)
        view = self.save(action="inquiry", account="A", semesterId="384")
        self.assertEqual(view["inquiry"]["projectId"], "1")

    def test_legacy_inquiry_is_migrated_only_on_save(self):
        self.create()
        config, _ = self.settings.read()
        config["INQUIRY_USER_DATA"] = {
            "label": "A", "cookies": {"JSESSIONID": "different-secret", "SERVERNAME": "c1"},
            "profileId": [10, "10", 12],
        }
        config["ENROLLMENT_DATA_API_PARAMS"] = {"semesterId": 384}
        write_config(self.path, config)
        before = self.path.read_bytes()
        _, view = self.settings.read()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn("secret", json.dumps(view))
        self.assertEqual(view["inquiry"], {"account": "A (2)", "projectId": "1", "semesterId": "384"})
        self.assertEqual([t["profileId"] for t in view["accounts"][1]["tables"]], ["10", "12"])
        self.save(action="network", proxy="")
        saved = tomllib.loads(self.path.read_text())
        self.assertNotIn("INQUIRY_USER_DATA", saved)
        self.assertNotIn("ENROLLMENT_DATA_API_PARAMS", saved)
        self.assertEqual(saved["USER_CONFIGS"][1]["cookies"], config["INQUIRY_USER_DATA"]["cookies"])
        self.assertEqual(saved["INQUIRY"]["account"], "A (2)")

    def test_legacy_duplicate_session_reuses_tables_and_preserves_plans(self):
        self.create()
        config, _ = self.settings.read()
        user = config["USER_CONFIGS"][0]
        user["tables"][0]["course_ids"] = ["7"]
        config["INQUIRY_USER_DATA"] = {"profileId": [10, 12], "cookies": user["cookies"]}
        write_config(self.path, config)
        view = self.settings.read()[1]
        self.assertEqual(view["inquiry"]["account"], "A")
        self.assertEqual(len(view["accounts"]), 1)
        tables = view["accounts"][0]["tables"]
        self.assertEqual([t["profileId"] for t in tables], ["10", "11", "12"])
        self.assertEqual([t["course_ids"] for t in tables], [["7"], [], []])

    def test_registrar_origins(self):
        write_config(self.path, {"EAMS_ORIGIN": "https://JW.SHIEP.EDU.CN:443/"})
        self.assertTrue(self.settings.read()[1]["isDefaultOrigin"])
        for origin, expected in [
            ("https://EXAMPLE.org:443/", "https://example.org"),
            ("https://example.org:8443", "https://example.org:8443"),
            ("http://127.0.0.1:8123", "http://127.0.0.1:8123"),
            ("http://[::1]:8123", "http://[::1]:8123"),
        ]:
            write_config(self.path, {"EAMS_ORIGIN": origin})
            self.assertEqual(self.settings.read()[1]["origin"], expected)
        for address in ("http://example.org", "http://localhost.example", "https://u:p@example.org",
                        "https://host/path", "https://host?x", "https://host#id", "http://[::1]foo", 1):
            write_config(self.path, {"EAMS_ORIGIN": address})
            reason = "server address" if isinstance(address, str) else "required fields"
            with self.subTest(address=address), self.assertRaisesRegex(ConfigError, reason):
                parse_config(self.path.read_bytes())

    def test_reject_malformed_config(self):
        for data, error, reason in [
            *[({"MAX_ATTEMPTS": n}, ConfigError, "MAX_ATTEMPTS") for n in (0, -1, True, 1.5, "5")],
            ({"USER_CONFIGS": {}}, ConfigError, "USER_CONFIGS"),
            ({"USE_PROXY": "false"}, ConfigError, "USE_PROXY"),
            ({"EAMS_ORIGIN": "http://127.0.0.1:81234"}, ConfigError, "server address"),
            ({"INQUIRY_USER_DATA": {"cookies": {"JSESSIONID": 123}}}, ConfigError, "Cookie values"),
            ({"INQUIRY": {}, "INQUIRY_USER_DATA": {}}, ValueError, "Cannot combine"),
            ({"INQUIRY_USER_DATA": {"tables": [{"profileId": 10, "course_ids": [7]}]}},
             ValueError, "planned courses"),
        ]:
            write_config(self.path, data)
            before = self.path.read_bytes()
            with self.subTest(data=data):
                with self.assertRaisesRegex(error, reason):
                    parse_config(before)
                with self.assertRaises(ConfigError) as caught:
                    self.create()
                self.assertIsInstance(caught.exception.__cause__, error)
                self.assertEqual(before, self.path.read_bytes())
