"""Windows taskbar geometry and transparent readout regressions."""

import ctypes
import unittest

from dorm_electricity.taskbar import free_space
from dorm_electricity.windows import _apply_alpha, _readout_layout


class TaskbarTests(unittest.TestCase):
    def test_secondary_clock_on_negative_coordinates(self):
        bounds = (-2560, 0, 0, 1440)
        bar = (-2560, 1392, 0, 1440)
        buttons = [("SystemTray.OmniButton", (-89, 1392, -12, 1440))]
        space = free_space(bounds, bar, 96, None, buttons)
        self.assertEqual(space.place(65, 26), (-158, 1403, 65, 26))

    def test_scaled_tray_and_crowded_taskbar(self):
        bounds = (0, 0, 3840, 2160)
        bar = (0, 2088, 3840, 2160)
        space = free_space(bounds, bar, 144, 3414, [])
        self.assertEqual(space.place(100, 40), (3308, 2104, 100, 40))
        buttons = [("Taskbar.TaskListButtonAutomationPeer", (3260, 2088, 3326, 2160))]
        self.assertIsNone(free_space(bounds, bar, 144, 3414, buttons).place(100, 40))

    def test_hidden_or_vertical_taskbar_has_no_horizontal_slot(self):
        bounds = (0, 0, 1920, 1080)
        for bar in ((0, 1078, 1920, 1126), (0, 1078, 1920, 1080), (0, 0, 48, 1080)):
            self.assertIsNone(free_space(bounds, bar, 96, None, []))

    def test_full_precision_and_dpi_scaling(self):
        for value in (None, "0", "-0.05", "12345.6789"):
            width, height, parts = _readout_layout(value, 96)
            self.assertEqual([p[0] for p in parts], ["\ue945", value or "—", "度"])
            self.assertLess(parts[-1][-1], width)
            scaled_width, scaled_height, _ = _readout_layout(value, 144)
            self.assertGreater(scaled_width, width)
            self.assertGreater(scaled_height, height)

    def test_transparent_gaps_and_premultiplied_text(self):
        for light, expected in ((False, 0x80808080), (True, 0x800C0C0C)):
            pixels = (ctypes.c_uint32 * 2)(0, 0x808080)
            _apply_alpha(pixels, light, background=1)
            self.assertEqual(list(pixels), [0x01000000, expected])
