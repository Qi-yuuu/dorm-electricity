"""Exercise startup, error recovery and account changes without contacting the school."""

from dataclasses import replace
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from dorm_electricity import desktop, store
from dorm_electricity.auto_login import SavedLogin
from dorm_electricity.config import Config, app_dir, load_config, save_config


class AutoLoginTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=self.enterContext(tempfile.TemporaryDirectory())))
        self.vault = self.enterContext(patch("dorm_electricity.auto_login.credentials"))
        self.vault.has_login.return_value = True
        self.enterContext(patch.object(desktop, "get_autostart", return_value=True))
        for name in ("set_autostart", "WindowsShell", "SettingsWindow", "WebViewSession", "messagebox"):
            self.enterContext(patch.object(desktop, name, side_effect=Mock if name == "WebViewSession" else None))
        self.enterContext(patch.object(desktop, "list_monitors", return_value=[]))
        self.enterContext(patch.object(desktop.edge, "prepare_bridge"))
        self.room = Config("test-id", "测试区", "A", "1", "101", independent_webview=True)
        save_config(self.room)
        self.app = None
        self.addCleanup(self.stop)
        self.start()

    def stop(self):
        if self.app:
            self.app.close()

    def start(self, refresh=False):
        self.stop()
        self.app = desktop.Desktop(Mock(), Mock(), background=True, refresh_on_start=refresh)

    def result(self, status="done", value="12.34"):
        self.app.webview.poll.return_value = (status, value)
        self.app.poll(time.time())
        self.assertIsNone(self.app.token)

    def opt_in(self):
        self.app.manual()
        self.result()
        self.assertTrue(self.app.save_login("synthetic-secret"))
        self.vault.save_login.assert_called_once_with("test-id", "synthetic-secret")

    def authorize(self):
        self.assertIsNotNone(self.app.token)
        cb = self.app.webview.begin.call_args.kwargs["authorize_login"]
        self.assertTrue(cb())
        self.assertFalse(cb())
        self.assertTrue(SavedLogin("test-id").blocked)

    def test_manual_first_then_hidden_start_and_quarter_hour(self):
        self.assertFalse(self.app.save_login("synthetic-secret"))
        self.vault.save_login.assert_not_called()
        self.opt_in()
        self.start(refresh=True)
        self.app.ui.show.assert_not_called()
        self.assertFalse(self.app.webview.begin.call_args.args[2])
        self.authorize()
        self.result()
        self.assertFalse(SavedLogin("test-id").blocked)
        self.app.begin(False)
        self.assertIn("authorize_login", self.app.webview.begin.call_args.kwargs)
        self.result()  # cached WebView2 session, no password needed
        self.app.manual()
        self.assertEqual(self.app.webview.begin.call_args.kwargs, {})
        self.result()
        for path in app_dir().iterdir():
            if path.is_file():
                self.assertNotIn(b"synthetic-secret", path.read_bytes())
                self.assertNotIn("synthetic-secret".encode("utf-16le"), path.read_bytes())
        self.assertNotIn("synthetic-secret", str(self.app.webview.mock_calls))
        self.assertNotIn("synthetic-secret", str(self.app.ui.mock_calls))

    def test_reject_pauses_across_restart_and_manual_login_does_not_retry_old_password(self):
        self.opt_in()
        self.app.begin(False)
        self.authorize()
        self.result("login_required", "expired")
        self.start(refresh=True)
        self.app.webview.begin.assert_not_called()
        self.assertTrue(self.app.login.blocked)
        self.app.manual()
        self.result()
        self.app.begin(False)
        self.assertEqual(self.app.webview.begin.call_args.kwargs, {})
        self.result("login_required", "expired")
        self.assertTrue(self.app.save_login("new-secret"))
        self.start(refresh=True)
        self.authorize()
        self.app.cancel()
        self.assertTrue(SavedLogin("test-id").blocked)

    def test_host_cancellation_cannot_clear_retry_lock(self):
        self.opt_in()
        self.app.begin(False)
        self.authorize()
        self.result("cancelled", "cancelled")
        self.assertTrue(SavedLogin("test-id").blocked)

    def test_account_switch_forgets_password_and_edge_never_uses_it(self):
        self.opt_in()
        self.app.save(replace(self.room, independent_webview=False))
        self.assertFalse(self.app.save_login("other"))
        self.assertTrue(self.app.login.enabled)
        self.app.save(replace(self.room, student_id="other"))
        self.vault.delete_login.assert_called_once_with("test-id")
        self.assertFalse(self.app.login.enabled)
        self.assertFalse(self.app.login_eligible)
        self.assertFalse(SavedLogin("test-id").enabled)

    def test_account_switch_fails_if_windows_cannot_delete(self):
        self.opt_in()
        self.vault.delete_login.side_effect = OSError("unavailable")
        with self.assertRaises(OSError):
            self.app.save(replace(self.room, student_id="other"))
        self.assertEqual(load_config().student_id, self.room.student_id)
        self.assertTrue(self.app.login.enabled)

    def test_no_retry_when_database_cannot_record_the_lock(self):
        self.opt_in()
        with patch.object(store, "set_settings", side_effect=sqlite3.Error):
            self.assertFalse(self.app.login.authorize())
        self.assertFalse(self.app.login.pending)

    def test_missing_credential_and_explicit_deletion(self):
        self.opt_in()
        self.vault.has_login.return_value = False
        self.start(refresh=True)
        self.assertTrue(self.app.login.blocked)
        self.assertEqual(self.app.webview.begin.call_args.kwargs, {})
        self.result()
        self.assertTrue(self.app.forget_login())
        self.vault.delete_login.assert_called_once_with("test-id")
        self.start(refresh=True)
        self.assertFalse(self.app.login.enabled)
        self.assertEqual(self.app.webview.begin.call_args.kwargs, {})
