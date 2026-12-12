"""Check old settings, the alert controls and the preview without using the system tray."""

from dataclasses import asdict, replace
import json
import os
import tempfile
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from dorm_electricity.config import Config, app_dir, load_config, save_config
from dorm_electricity.desktop import query_key
from dorm_electricity.settings_ui import SettingsWindow


class AlertSettingsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=directory))
        self.config = Config("00000", "测试区", "A栋", "2", "201", independent_webview=True)

    def make_window(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.preview = Mock(return_value=True)
        return SettingsWindow(root, self.config, [], on_save=save_config, on_refresh=Mock(),
                              on_cancel=Mock(), on_install=Mock(), on_hide=root.withdraw, on_preview=self.preview)

    def test_upgrade_and_room_identity(self):
        old = asdict(self.config)
        del old["alert_enabled"], old["alert_threshold"]
        app_dir().mkdir(parents=True)
        (app_dir() / "settings.json").write_text(json.dumps(old), encoding="utf-8")
        loaded = load_config()
        self.assertTrue(loaded.alert_enabled)
        self.assertEqual(loaded.alert_threshold, "20")
        changed = replace(loaded, alert_enabled=False, alert_threshold="12.5")
        save_config(changed)
        self.assertEqual(load_config(), changed)
        self.assertEqual(query_key(loaded), query_key(changed))
        self.assertEqual(set(changed.query_fields()), {"student_id", "area", "building", "floor", "room"})

    def test_validation(self):
        for threshold in ("", "0", "-1", "NaN", "1e3", "1.2.3", "2度", "1.123456789", True, 20):
            with self.subTest(threshold=threshold), self.assertRaises(ValueError):
                save_config(replace(self.config, alert_threshold=threshold))
        with self.assertRaises(ValueError):
            save_config(replace(self.config, alert_enabled=1))

    def test_edit_preview_and_save(self):
        ui = self.make_window()
        self.assertTrue(ui._alert_switch.instate(["selected"]))
        self.assertTrue(ui._save_button.instate(["disabled"]))
        ui._alert_threshold.set("12.5")
        ui._preview_button.invoke()
        self.preview.assert_called_once_with("12.5")
        self.assertFalse((app_dir() / "settings.json").exists())
        ui._save_button.invoke()
        self.assertEqual(load_config().alert_threshold, "12.5")
        ui._alert_threshold.set("wrong")
        self.assertTrue(ui._save_button.instate(["disabled"]))
        self.assertTrue(ui._preview_button.instate(["disabled"]))
        ui._alert_switch.invoke()
        self.assertTrue(ui._threshold_entry.instate(["disabled"]))
        self.assertTrue(ui._preview_button.instate(["disabled"]))
        ui._save_button.invoke()
        self.assertEqual(load_config(), replace(self.config, alert_threshold="12.5", alert_enabled=False))

    def test_status_and_preview_failure(self):
        ui = self.make_window()
        ui.set_status(value="4", low_power=True)
        self.assertIn("偏低", ui._warning.get())
        self.preview.return_value = False
        ui._preview_button.invoke()
        self.assertIn("无法发送", ui._alert_hint["text"])
        self.assertEqual(ui._reading.get(), "4")
        ui.set_status(value="20")
        self.assertFalse(ui._warning.get())


if __name__ == "__main__":
    unittest.main()
