"""Exercise tray notifications and callbacks without touching the real desktop."""

from collections import deque
import ctypes
import unittest
from unittest.mock import Mock, patch

from dorm_electricity.windows import WindowsShell, _NotifyIcon


class WindowsAlertTests(unittest.TestCase):
    def setUp(self):
        self.notify = self.enterContext(patch("dorm_electricity.windows._notify", return_value=True))
        self.shell = WindowsShell.__new__(WindowsShell)
        self.shell._closed = False
        self.shell._installed = True
        self.shell._data = _NotifyIcon(size=ctypes.sizeof(_NotifyIcon), window=42, id=1,
                                       flags=0x87, tip="private room", version=4)

    def notification(self):
        command, data = self.notify.call_args.args
        self.assertEqual(command, 1)  # NIM_MODIFY
        return ctypes.cast(data, ctypes.POINTER(_NotifyIcon)).contents

    def test_alert_uses_a_separate_payload_without_room_data(self):
        original = bytes(self.shell._data)
        self.assertTrue(self.shell.notify_low_power("19.95", "20"))
        self.notify.assert_called_once()
        alert = self.notification()
        self.assertEqual((alert.window, alert.id, alert.flags), (42, 1, 0x10))
        self.assertEqual((alert.title, alert.info_flags), ("宿舍电量不足", 2))
        self.assertIn("剩余 19.95 度", alert.info)
        self.assertIn("低于提醒值 20 度", alert.info)
        self.assertNotIn("private", alert.info)
        self.assertEqual(alert.tip, "")
        self.assertEqual(bytes(self.shell._data), original)

    def test_preview_is_identifiable(self):
        self.assertTrue(self.shell.notify_low_power("0", "0.5", preview=True))
        alert = self.notification()
        self.assertEqual((alert.title, alert.info_flags), ("低电量提醒预览", 1))
        self.assertIn("示例", alert.info)

    def test_recovery_after_explorer_restart(self):
        self.notify.side_effect = [False, False, True, True, True]
        self.assertTrue(self.shell.notify_low_power("0", "20"))
        self.assertEqual([call.args[0] for call in self.notify.call_args_list], [1, 1, 0, 4, 1])
        self.assertTrue(self.shell._installed)
        self.assertEqual(self.shell._data.info, "")
        self.assertIn("剩余 0 度", self.notification().info)

    def test_rejected_alert_does_not_break_normal_icon_updates(self):
        self.notify.side_effect = [False, True]
        self.assertFalse(self.shell.notify_low_power("-0.1", "15"))
        self.assertEqual([call.args[0] for call in self.notify.call_args_list], [1, 1])
        self.assertTrue(self.shell._installed)
        self.assertEqual(self.notification().flags, 0x87)

    def test_no_delivery_when_tray_missing_or_closed(self):
        self.shell._installed = False
        self.notify.return_value = False
        self.assertFalse(self.shell.notify_low_power("-1.5", "20"))
        self.notify.assert_called_once()
        self.shell._closed = True
        self.assertFalse(self.shell.notify_low_power("-1.5", "20"))
        self.notify.assert_called_once()

    def test_only_click_queues_settings_on_tk_thread(self):
        self.shell.root = Mock()
        self.shell._pending = deque()
        self.shell._taskbar_created = 0xC000
        settings = Mock()
        self.shell._actions = {1: settings}
        for event in (0x402, 0x403, 0x404, 0x405):  # show, hide, timeout, click
            self.shell._handle(42, self.shell.TRAY_MESSAGE, 0, (1 << 16) | event)
        settings.assert_not_called()
        self.assertEqual(list(self.shell._pending), [1])
        self.shell._dispatch_actions()
        settings.assert_called_once_with()
