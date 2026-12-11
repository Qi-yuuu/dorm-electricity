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
