"""Check real desktop query transitions with local storage and simulated notifications."""

import os
import tempfile
import time
import tkinter as tk
import unittest
from dataclasses import replace
from unittest.mock import ANY, Mock, call, patch

from dorm_electricity import desktop, store
from dorm_electricity.config import Config, save_config


class AlertFlowTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=directory))
        self.enterContext(patch.object(desktop, "get_autostart", return_value=False))
        self.enterContext(patch.object(desktop, "set_autostart"))
        self.enterContext(patch.object(desktop, "list_monitors", return_value=[]))
        self.enterContext(patch.object(desktop.edge, "prepare_bridge"))
        self.enterContext(patch.object(desktop.edge, "launch_query"))
        self.enterContext(patch.object(desktop, "WebViewSession", side_effect=Mock))
        self.notify = Mock(return_value=True)
        self.enterContext(patch.object(desktop, "WindowsShell",
                                       side_effect=lambda *_: Mock(notify_low_power=self.notify)))
        self.room = Config("00001", "测试区", "A栋", "1", "101", independent_webview=True)
        self.app = None
        self.addCleanup(self.close_app)

    def close_app(self):
        if self.app is not None:
            self.app.close()
            self.app = None

    def start(self, config=None):
        self.close_app()
        if config is not None:
            save_config(config)
        root = tk.Tk()
        root.withdraw()
        self.app = desktop.Desktop(root, Mock(), background=True, refresh_on_start=False)

    def webview_result(self, value, *, interactive=False):
        if self.app.token is None:
            self.app.begin(interactive)
        self.assertIsNotNone(self.app.token)
        self.app.webview.poll.return_value = ("done", value)
        self.app.poll(time.time())
        self.assertIsNone(self.app.token)
        self.assertEqual(self.app.value, value)

    def test_strict_threshold_and_recovery_across_restarts(self):
        self.start(self.room)
        self.webview_result("20.00")
        self.notify.assert_not_called()
        self.webview_result("19.99", interactive=True)
        self.notify.assert_called_once_with("19.99", "20")
        self.webview_result("18")
        self.start()
        self.assertEqual(self.app.value, "18")
        self.webview_result("17")
        self.notify.assert_called_once()
        self.webview_result("20")
        self.webview_result("0")
        self.webview_result("30")
        self.webview_result("-0.1")
        self.assertEqual(self.notify.call_args_list,
                         [call("19.99", "20"), call("0", "20"), call("-0.1", "20")])

    def test_edge_errors_and_cancellation_do_not_rearm_or_alert(self):
        self.start(replace(self.room, independent_webview=False))
        store.set_extension_ready(True)

        def complete(kind, **fields):
            self.app.begin(False)
            job = {"browser": "edge", "token": self.app.token}
            self.assertTrue(store.handle_message(dict(job, type="claim"))["ok"])
            self.assertTrue(store.handle_message(dict(job, type=kind, **fields))["ok"])
            self.app.poll(time.time())

        complete("error", message="网络异常")
        self.notify.assert_not_called()
        complete("result", value="19")
        self.notify.assert_called_once_with("19", "20")
        self.app.manual()
        self.app.cancel()
        complete("error", message="网络异常")
        complete("result", value="18.5")
        self.notify.assert_called_once()

    def test_change_threshold_disable_and_reenable_wait_for_fresh_reading(self):
        self.start(self.room)
        self.webview_result("19")
        changed = replace(self.room, alert_threshold="19.5")
        self.app.save(changed)
        self.assertIsNone(self.app.token)
        self.notify.assert_called_once()
        self.webview_result("19.4")
        self.notify.assert_called_with("19.4", "19.5")
        self.app.save(replace(changed, alert_enabled=False))
        self.webview_result("17")
        self.app.save(changed)
        self.assertEqual(self.notify.call_count, 2)
        self.webview_result("16")
        self.assertEqual(self.notify.call_count, 3)

    def test_cached_low_reading_alone_is_not_a_new_alert(self):
        self.start(replace(self.room, alert_enabled=False))
        self.webview_result("12")
        self.start(self.room)
        self.assertEqual(self.app.value, "12")
        self.notify.assert_not_called()
        self.webview_result("11.8")
        self.notify.assert_called_once_with("11.8", "20")

    def test_new_room_starts_its_own_low_power_episode(self):
        self.start(self.room)
        self.webview_result("9")
        self.app.save(replace(self.room, building="B栋"))
        self.app.root.update_idletasks()  # Saving a different room schedules a manual query.
        self.notify.assert_called_once()
        self.webview_result("9")
        self.assertEqual(self.notify.call_count, 2)

    def test_unsent_notification_retries_on_next_successful_reading(self):
        self.start(self.room)
        self.notify.side_effect = [False, True]
        for value in ("12", "11", "10"):
            self.webview_result(value)
        self.assertEqual(self.notify.call_args_list, [call("12", "20"), call("11", "20")])

    def test_preview_neither_consumes_nor_resets_real_alert(self):
        self.start(self.room)
        self.app.preview_alert("20")
        self.notify.assert_called_once_with(ANY, "20", preview=True)
        self.assertLess(float(self.notify.call_args.args[0]), 20)
        self.app.webview.begin.assert_not_called()
        self.assertIsNone(self.app.value)
        self.webview_result("19")
        self.notify.assert_called_with("19", "20")
        self.app.preview_alert("10")
        self.assertEqual(self.app.value, "19")
        self.webview_result("18")
        self.assertEqual(self.notify.call_count, 3)
