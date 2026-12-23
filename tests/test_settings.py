import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config_loader import write_config
from webui.settings import ConfigError, Settings, StaleConfig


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
        self.save(
            action="account",
            label="B",
            previous="A",
            tables=[{"profileId": "10"}],
            JSESSIONID="updated",
            SERVERNAME="",
        )
        user = self.settings.read()[0]["USER_CONFIGS"][0]
        self.assertEqual(user["cookies"], {"JSESSIONID": "updated", "SERVERNAME": "node-secret"})

    def test_conflict_does_not_overwrite(self):
        old = self.create()
        self.save(
            action="network",
            projectId="1",
            semesterId="2",
            useProxy=True,
            proxy="socks5://secret:password@localhost:8080",
        )
        self.assertNotIn("secret", json.dumps(self.settings.read()[1]))
        before = self.path.read_bytes()
        with self.assertRaises(StaleConfig):
            self.settings.save({"revision": old["revision"], "action": "remove", "label": "A"})
        self.assertEqual(self.path.read_bytes(), before)

    def test_tables_are_optional_but_removing_plans_requires_confirmation(self):
        view = self.save(action="account", label="A", tables=[])
        self.assertEqual(view["accounts"][0]["tables"], [])
        edit = dict(action="account", previous="A", label="A")
        self.save(**edit, tables=[{"profileId": "10"}])
        self.save(action="plan", edits=[{"label": "A", "profileId": "10", "course_ids": ["x"]}])
        before = self.path.read_bytes()
        for data in ({}, {"tables": []}):
            with self.assertRaises(ConfigError):
                self.save(**edit, **data)
            self.assertEqual(self.path.read_bytes(), before)
        view = self.save(**edit, tables=[], confirmRemoval=True)
        self.assertEqual(view["accounts"][0]["tables"], [])

    def test_invalid_file_and_failed_replace(self):
        self.path.write_text("this is invalid TOML")
        with self.assertRaises(ConfigError):
            self.create()
        self.assertEqual(self.path.read_text(), "this is invalid TOML")
        self.path.write_text("existing = true")
        with patch("config_loader.os.replace", side_effect=OSError), self.assertRaises(ConfigError):
            self.create()
        self.assertEqual(self.path.read_text(), "existing = true")
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_proxy_validation_and_reuse(self):
        form = dict(action="network", projectId="1", semesterId="2")
        for address in ("", "bad", "socks5://a b:1080", "http://localhost:70000", "http://localhost"):
            with self.subTest(address=address), self.assertRaises(ConfigError):
                self.save(**form, useProxy=True, proxy=address)
            self.assertFalse(self.path.exists())
        address = "socks5://user:proxy-secret@localhost:1080"
        self.save(**form, useProxy=True, proxy=address)
        self.save(**form, useProxy=False)
        view = self.save(**form, useProxy=True, proxy="")
        self.assertNotIn("proxy-secret", json.dumps(view))
        self.assertEqual(self.settings.read()[0]["proxies"]["all"], address)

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
        self.assertEqual(view["inquiry"]["profiles"], ["123"])
        self.assertTrue(self.path.is_symlink())
        saved = self.settings.read()[0]
        self.assertEqual(saved["version"], 42)
        self.assertEqual(
            saved["USER_CONFIGS"][0]["tables"][0],
            {"profileId": 10, "custom": True, "course_ids": ["7", "8"]},
        )
        with self.assertRaises(ConfigError):
            self.save(action="account", previous="A", label="A", tables=[{"profileId": "11"}])

    def test_bad_plan_is_atomic(self):
        self.create()
        before = self.path.read_bytes()
        for bad in (["x", "x"], ["\na"], ["id:true:0"], [{}], "123"):
            with self.assertRaises(ConfigError):
                self.save(
                    action="plan",
                    edits=[
                        {"label": "A", "profileId": "10", "course_ids": ["first"]},
                        {"label": "A", "profileId": "11", "course_ids": bad},
                    ],
                )
            self.assertEqual(self.path.read_bytes(), before)

    def test_reject_malformed_or_redirected_config(self):
        for data in [
            {"USER_CONFIGS": {}},
            {"USE_PROXY": "false"},
            {"EAMS_ORIGIN": "http://127.0.0.1:8123"},
            {"INQUIRY_USER_DATA": {"cookies": {"JSESSIONID": 123}}},
        ]:
            write_config(self.path, data)
            before = self.path.read_bytes()
            with self.assertRaises(ConfigError):
                self.create()
            self.assertEqual(before, self.path.read_bytes())
