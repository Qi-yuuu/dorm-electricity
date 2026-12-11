"""Desktop query cancellation and whole-browser exit recovery."""

import os
import tempfile
import time
import tkinter as tk
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from dorm_electricity import desktop, store
from dorm_electricity.config import Config, save_config


class CancelQueryTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=directory))
        self.room = Config("00000", "普陀校外公寓", "同普路1号楼", "4", "1403")
        self.reading = {"room_key": desktop.query_key(self.room), "value": "12.34", "updated": "08:15"}
        save_config(self.room)
        store.set_setting("reading", self.reading)
        store.set_setting("extension_ready", True)
        self.enterContext(patch.object(desktop, "get_autostart", return_value=False))
        self.enterContext(patch.object(desktop, "list_monitors", return_value=[]))
        self.enterContext(patch.object(desktop, "WindowsShell"))
        self.enterContext(patch.object(desktop.edge, "prepare_bridge"))
        self.launch = self.enterContext(patch.object(desktop.edge, "launch_query"))
        self.window_open = self.enterContext(patch.object(desktop, "edge_window_open"))
        root = tk.Tk()
        root.withdraw()
        self.app = desktop.Desktop(root, Mock(), background=True, refresh_on_start=False)
        self.addCleanup(self.app.close)
        self.assertIsNone(self.app.token)
        self.launch.assert_not_called()

    def assert_reading_kept(self):
        self.assertEqual(store.get_setting("reading"), self.reading)
        self.assertEqual((self.app.value, self.app.updated), ("12.34", "08:15"))
        self.assertEqual(self.app.config, self.room)

    def test_button_cancels_and_old_token_cannot_overwrite(self):
        button = self.app.ui._refresh
        self.assertEqual(button["text"], "立即查询")
        button.invoke()
        token = self.app.token
        self.assertTrue(store.handle_message({"type": "claim", "token": token, "browser": "edge"})["ok"])
        self.app.manual()  # The tray action remains a query request while busy.
        self.launch.assert_called_once_with(token)
        self.app.ui._fields["student_id"].set("unsaved")
        self.assertEqual(button["text"], "取消查询")
        self.assertTrue(button.instate(["!disabled"]))
        button.invoke()
        self.assertIsNone(self.app.token)
        self.assertEqual(button["text"], "立即查询")
        self.assertTrue(button.instate(["disabled"]))  # Unsaved edits still gate a fresh query.
        self.assertIn("已取消", self.app.message)
        self.assertIsNone(store.job_state(token))
        self.assertFalse(store.handle_message({"type": "result", "browser": "edge", "token": token, "value": "999"})["ok"])
        self.assert_reading_kept()
        self.launch.assert_called_once()

    def test_browser_exit_requires_continuous_absence_after_claim(self):
        self.app.manual()
        token = self.app.token
        self.app.poll(time.time())
        self.window_open.assert_not_called()  # Edge may still be starting.
        self.assertTrue(store.handle_message({"type": "claim", "token": token, "browser": "edge"})["ok"])
        for stamp, window in [(1, False), (4, False), (4.5, True), (5, False), (9, None),
                              (10, False), (13.9, False), (14.1, False)]:
            self.window_open.return_value = window
            with patch.object(desktop.time, "monotonic", return_value=stamp):
                self.app.poll(time.time())
            self.assertEqual(self.app.token, token if stamp < 14 else None)
        self.assertIn("Edge 已关闭", self.app.message)
        self.assertTrue(self.app.ui._refresh.instate(["!disabled"]))
        self.assert_reading_kept()
        self.assertFalse(store.handle_message({"type": "result", "token": token, "browser": "edge", "value": "999"})["ok"])
        self.app.ui._refresh.invoke()
        self.assertNotEqual(self.app.token, token)
        self.assertEqual(store.job_state(self.app.token)["status"], "pending")

    def test_legacy_extension_cannot_take_edge_query(self):
        self.app.begin(False)
        self.assertIsNone(self.app.token)
        self.assertIn("Edge", self.app.message)
        self.assert_reading_kept()
        self.app.manual()
        self.launch.assert_called_once_with(self.app.token)
        self.assertFalse(store.handle_message({"type": "claim", "token": self.app.token})["ok"])
        self.assertTrue(store.handle_message({"type": "claim", "token": self.app.token, "browser": "edge"})["ok"])
        self.app.poll(time.time())
        self.window_open.assert_called_once_with()

    def test_hidden_edge_completes_scheduled_query(self):
        store.set_extension_ready(True)
        self.app.begin(False)
        token = self.app.token
        self.assertTrue(store.handle_message({"type": "claim", "browser": "edge", "token": token})["ok"])
        self.window_open.return_value = False
        for stamp in (1, 8):
            with patch.object(desktop.time, "monotonic", return_value=stamp):
                self.app.poll(time.time())
        self.assertEqual(self.app.token, token)
        self.window_open.assert_not_called()
        self.assertTrue(store.handle_message({"type": "result", "browser": "edge", "token": token, "value": "11"})["ok"])
        self.app.poll(time.time())
        self.assertIsNone(self.app.token)
        self.assertEqual(store.get_setting("reading")["value"], "11")

    def test_pending_scheduled_query_opens_edge_after_grace_period(self):
        store.set_extension_ready(True)
        self.app.begin(False)
        with patch.object(desktop.time, "time", return_value=self.app.started + 35):
            self.app.poll(self.app.started + 34)
            self.launch.assert_not_called()
            self.app.poll(self.app.started + 35)
            self.launch.assert_called_once_with(self.app.token)

    def test_background_only_times_out_without_opening_edge_and_can_retry(self):
        self.app.config = replace(self.room, background_query=True)
        store.set_extension_ready(True)
        self.app.begin(False)
        self.app.poll(self.app.started + 35)
        self.assertIsNotNone(self.app.token)
        self.app.poll(self.app.started + 90)
        self.assertIsNone(self.app.token)
        self.launch.assert_not_called()
        self.assertFalse(self.app.paused)
        self.assertEqual(store.get_setting("reading"), self.reading)
        self.app.begin(False)
        self.assertTrue(store.handle_message({"type": "claim", "browser": "edge", "token": self.app.token})["ok"])
        self.app.poll(self.app.started + 91)
        self.assertIsNotNone(self.app.token)
        self.launch.assert_not_called()
        self.app.cancel()
        self.app.manual()
        self.launch.assert_called_once_with(self.app.token)
