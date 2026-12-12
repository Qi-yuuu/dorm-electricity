"""Private WebView2 session routing, cancellation and stale-document checks."""

import os
import queue
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from dorm_electricity import store
from dorm_electricity.config import Config
from dorm_electricity.webview_session import EPAY, SSO, WebViewSession


class WebViewSessionTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=folder))
        self.config = Config("00000", "普陀校外公寓", "同普路1号楼", "4", "1403", independent_webview=True)
        self.host = Mock(ready=False, commands=queue.Queue(), events=queue.Queue())
        self.host.process.poll.return_value = None
        self.create = self.enterContext(patch("dorm_electricity.webview_session.Host", return_value=self.host))
        self.session = WebViewSession()
        self.addCleanup(self.session.close)
        self.token = store.start_job(self.config, True)
        self.session.begin(self.token, self.config, True)
        self.send(event="ready")
        self.assertEqual(self.host.commands.get_nowait(), {"op": "start", "token": self.token, "interactive": True})

    def send(self, **event):
        self.host.events.put({"token": self.token, **event})
        return self.session.poll()

    def action(self, request, kind, origin=EPAY, document="form", **fields):
        return self.send(event="message", origin=origin, document=document,
                         data={"document": document, "token": self.token, "request": request, "type": kind, **fields})

    def test_interactive_login_leaves_the_schools_controls_to_the_user(self):
        self.send(event="document", origin=SSO, document="manual")
        self.assertTrue(self.host.commands.empty())
        self.assertIn("扫码", self.session.progress())
        self.send(event="document", origin=EPAY, document="returned")
        self.assertEqual(self.host.commands.get_nowait()["op"], "eval")

    def test_query_checks_document_phase_and_numeric_result(self):
        self.assertIsNone(store.handle_message({"type": "poll", "browser": "edge"})["token"])
        self.assertFalse(store.handle_message({"type": "claim", "browser": "edge", "token": self.token})["ok"])
        self.send(event="document", origin=EPAY, document="form")
        self.assertEqual(self.host.commands.get_nowait()["op"], "eval")
        self.action(1, "result", value="12")
        self.assertFalse(self.host.commands.get_nowait()["ok"])
        self.action(2, "phase", document="stale", phase="type")
        self.assertTrue(self.host.commands.empty())
        for request, phase in enumerate(("type", "form", "read"), 2):
            self.action(request, "phase", phase=phase)
            self.assertTrue(self.host.commands.get_nowait()["ok"])
        self.action(5, "result", value="other")
        self.assertFalse(self.host.commands.get_nowait()["ok"])
        self.assertEqual(self.action(6, "result", value="0.00"), ("done", "0.00"))
        self.assertTrue(self.host.commands.get_nowait()["ok"])

    def test_hidden_round_reuses_host_and_cannot_initiate_login(self):
        self.session.idle()
        self.assertEqual(self.host.commands.get_nowait()["op"], "idle")
        old = self.token
        self.token = store.start_job(self.config, False)
        self.session.begin(self.token, self.config, False)
        self.create.assert_called_once()
        self.assertFalse(self.host.commands.get_nowait()["interactive"])
        self.send(event="closed", token=old)
        self.assertEqual(self.session.token, self.token)
        self.send(event="document", origin=SSO, document="sso")
        self.assertEqual(self.host.commands.get_nowait()["op"], "eval")
        self.action(1, "login", origin=SSO, document="sso")
        self.assertFalse(self.host.commands.get_nowait()["ok"])
        result = self.action(2, "login_required", origin=SSO, document="sso")
        self.assertEqual(result[0], "login_required")

    def test_different_account_uses_separate_browser_data(self):
        initial = self.create.call_args.args[0]
        self.session.idle()
        self.session.begin("second", replace(self.config, student_id="00001"), True)
        self.assertNotEqual(initial, self.create.call_args.args[0])
        self.host.close.assert_called_once()

    def test_native_login_authorization_is_one_time_and_never_a_web_message(self):
        authorize = Mock(return_value=True)
        self.session.idle()
        self.host.commands.get_nowait()
        self.session.begin(self.token, self.config, False, authorize_login=authorize)
        self.assertTrue(self.host.commands.get_nowait()["autoLogin"])
        self.send(event="login_ready", origin=SSO, document="old", token="stale")
        self.send(event="login_ready", origin=EPAY, document="other")
        self.action(1, "login_ready", origin=SSO, document="fake")
        authorize.assert_not_called()
        self.assertTrue(self.host.commands.empty())
        for _ in range(2):
            self.send(event="login_ready", origin=SSO, document="trusted")
        authorize.assert_called_once_with()
        self.assertEqual(self.host.commands.get_nowait(),
                         {"op": "login", "token": self.token, "document": "trusted"})
        self.assertTrue(self.host.commands.empty())
        self.session.idle()
        self.host.commands.get_nowait()
        self.session.begin("manual", self.config, True, authorize_login=authorize)
        self.assertNotIn("autoLogin", self.host.commands.get_nowait())
        self.send(event="login_ready", token="manual", origin=SSO, document="manual")
        authorize.assert_called_once_with()
        self.assertTrue(self.host.commands.empty())

    def open_catalog(self):
        self.session.idle()
        self.assertEqual(self.host.commands.get_nowait()["op"], "idle")
        self.token = "catalog-test"
        self.session.begin_catalog(self.token, self.config.student_id)
        self.assertTrue(self.session.uses_account(self.config.student_id))
        self.assertFalse(self.session.uses_account("9999"))
        self.assertEqual(self.host.commands.get_nowait(),
                         {"op": "start", "token": self.token, "interactive": True, "catalog": True})
        self.send(event="document", origin=SSO, document="waiting")
        self.assertTrue(self.host.commands.empty())
        self.send(event="document", origin=EPAY, document="form")
        script = self.host.commands.get_nowait()["script"]
        arguments = script.rsplit("startWebViewPortal(", 1)[1]
        self.assertIn('"catalog":true', arguments)
        self.assertIn('"config":{}', arguments)
        self.assertNotIn("student_id", arguments)
        for request, phase in enumerate(("type", "form"), 1):
            self.action(request, "phase", phase=phase)
            self.assertTrue(self.host.commands.get_nowait()["ok"])

    def test_catalog_walk_backtrack_and_reuse_profile(self):
        self.open_catalog()
        branches = [
            ([], ["甲", "乙"]),
            (["甲"], ["E 座", "北区"]),
            (["甲", "E 座"], ["一楼", "B1"]),
            (["甲", "E 座", "B1"], ["B-2", "B-01"]),
            (["甲", "北区"], ["1", "2"]),
            (["乙"], ["另一栋"]),
        ]
        for request, (path, labels) in enumerate(branches, 3):
            if path:
                self.session.request_options(path)
                self.assertEqual(self.host.commands.get_nowait(), {
                    "op": "reply", "token": self.token, "document": "form", "ok": True,
                    "request": request - 1, "path": path,
                })
                with self.assertRaises(ValueError):
                    self.session.request_options(path)
            self.assertEqual(self.action(request, "options", path=path, options=labels),
                             ("options", (tuple(path), tuple(labels))))
            self.assertTrue(self.host.commands.empty())
            self.assertIsNone(self.action(request, "options", path=path, options=labels))
            self.assertTrue(self.host.commands.empty())
            with self.assertRaises(ValueError):
                self.session.request_options(["未显示的区域"])
        self.session.idle()
        self.assertEqual(self.host.commands.get_nowait()["op"], "idle")
        with self.assertRaises(ValueError):
            self.session.request_options(["甲"])
        self.session.begin("query", self.config, False)
        self.create.assert_called_once()
        self.assertNotIn("catalog", self.host.commands.get_nowait())

    def test_catalog_and_reading_are_mutually_exclusive(self):
        self.send(event="document", origin=EPAY, document="form")
        self.host.commands.get_nowait()
        for request, phase in enumerate(("type", "form"), 1):
            self.action(request, "phase", phase=phase)
            self.assertTrue(self.host.commands.get_nowait()["ok"])
        self.assertIsNone(self.action(3, "options", path=[], options=["甲"]))
        self.assertFalse(self.host.commands.get_nowait()["ok"])
        self.open_catalog()
        self.assertIsNone(self.action(3, "phase", phase="read"))
        self.assertFalse(self.host.commands.get_nowait()["ok"])
        self.assertEqual(self.session.phase, "form")
        self.assertIsNone(self.action(4, "result", value="12.0"))
        self.assertFalse(self.host.commands.get_nowait()["ok"])
        self.assertIsNone(self.action(5, "options", origin=SSO, path=[], options=["甲"]))
        self.assertTrue(self.host.commands.empty())

    def test_catalog_invalid_options_and_wrong_branch(self):
        self.open_catalog()
        for i, labels in enumerate(([], ["请选择区域"], ["  "], ["甲", "甲"], ["x" * 81],
                                    ["a\nb"], [1], None, "field", list(map(str, range(257)))), 3):
            with self.subTest(options=labels):
                self.assertEqual(self.action(i, "options", path=[], options=labels)[0], "error")
                self.assertFalse(self.host.commands.get_nowait()["ok"])
        self.action(20, "options", path=[], options=["东", "西"])
        self.session.request_options(("西",))
        self.host.commands.get_nowait()
        self.assertEqual(self.action(21, "options", path=["东"], options=["1号"])[0], "error")
        self.assertFalse(self.host.commands.get_nowait()["ok"])

    def test_navigation_invalidates_deferred_catalog_reply(self):
        self.open_catalog()
        self.action(3, "options", path=[], options=["区域"])
        self.assertEqual(self.send(event="document", origin=SSO, document="other")[0], "error")
        with self.assertRaises(ValueError):
            self.session.request_options(["区域"])
        self.assertTrue(self.host.commands.empty())
