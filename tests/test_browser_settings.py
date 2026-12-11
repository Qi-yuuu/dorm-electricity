"""Edge installation UI and compatibility with previously saved dorms."""

import json
import os
import tempfile
import tkinter as tk
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import Mock, patch

from dorm_electricity.config import Config, app_dir, load_config, save_config
from dorm_electricity.desktop import query_key
from dorm_electricity.settings_ui import SettingsWindow


class BrowserSettingsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=directory))
        self.room = Config("001", "普陀校外公寓", "同普路1号楼", "4", "1403", "DISPLAY2", True)

    def test_new_and_upgraded_settings(self):
        self.assertEqual(load_config(), Config())
        self.assertFalse(load_config().keep_edge_open)
        self.assertFalse(load_config().background_query)
        self.assertFalse(load_config().independent_webview)
        self.assertNotIn("browser", asdict(load_config()))
        app_dir().mkdir(parents=True)
        settings = app_dir() / "settings.json"
        for legacy_browser in ({}, {"browser": "chrome"}, {"browser": "edge"}):
            with self.subTest(legacy_browser=legacy_browser):
                legacy = asdict(self.room) | legacy_browser
                del legacy["keep_edge_open"]
                del legacy["background_query"]
                del legacy["independent_webview"]
                settings.write_text(json.dumps(legacy), encoding="utf-8")
                loaded = load_config()
                self.assertEqual(loaded, self.room)
                # Room key used for this fixture by the dual-browser release.
                self.assertEqual(query_key(loaded), "f46dddbc9710b6b3790359bed48aa1b6490f14925c44af86d574ce12200bf3c4")
                self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), legacy)
                save_config(loaded)
                self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), asdict(self.room))

        keep = replace(self.room, keep_edge_open=True)
        legacy = asdict(keep)
        del legacy["background_query"]
        del legacy["independent_webview"]
        settings.write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual(load_config(), keep)
        background = replace(self.room, background_query=True)
        legacy = asdict(background)
        del legacy["independent_webview"]
        settings.write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual(load_config(), background)

    def test_four_modes_can_be_saved_without_changing_room_identity(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        settings_button_clicked = Mock()
        ui = SettingsWindow(root, self.room, [], on_save=save_config, on_refresh=Mock(),
                            on_cancel=Mock(), on_install=Mock(), on_hide=root.withdraw,
                            on_background_settings=settings_button_clicked)
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)
        buttons = {w["text"]: w for w in widgets(root) if w.winfo_class() == "TRadiobutton"}
        self.assertTrue(buttons["查询后关闭"].instate(["selected"]))
        modes = (("保留最后窗口", True, False, False), ("关窗后台查询", False, True, False),
                 ("独立 WebView2（推荐）", False, False, True), ("查询后关闭", False, False, False))
        for name, keep, background, independent in modes:
            with self.subTest(name=name):
                buttons[name].invoke()
                self.assertEqual(sum(b.instate(["selected"]) for b in buttons.values()), 1)
                self.assertEqual(bool(ui._background_settings.winfo_manager()), background)
                self.assertEqual(bool(ui._extension_setup.winfo_manager()), not independent)
                if background:
                    ui._background_settings.invoke()
                self.assertTrue(ui._save_button.instate(["!disabled"]))
                ui._save_button.invoke()
                loaded = load_config()
                self.assertEqual(loaded, replace(self.room, keep_edge_open=keep, background_query=background,
                                                 independent_webview=independent))
                self.assertEqual(loaded.query_fields(), self.room.query_fields())
                self.assertEqual(len(loaded.query_fields()), 5)
                self.assertEqual(query_key(loaded), query_key(self.room))
        settings_button_clicked.assert_called_once_with()

    def test_conflicting_and_invalid_mode_values(self):
        for flags in (dict(keep_edge_open=True, background_query=True),
                      dict(keep_edge_open=True, independent_webview=True),
                      dict(background_query=True, independent_webview=True),
                      dict(independent_webview=1)):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                save_config(replace(self.room, **flags))

    def test_edge_installation_guide(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        install = Mock()
        ui = SettingsWindow(root, self.room, [], on_save=Mock(), on_refresh=Mock(),
                            on_cancel=Mock(), on_install=install, on_hide=root.withdraw)
        self.assertEqual(ui._install_button["text"], "安装 Edge 扩展")
        ui._install_button.invoke()
        install.assert_called_once_with()
        self.assertTrue(ui.show_installation_guide(Path("example"), "edge://extensions/"))
        guide = ui._install_guide
        self.assertEqual(guide.title(), "安装 Edge 扩展")
        self.assertFalse(ui.show_installation_guide(Path("example"), "edge://extensions/"))
        self.assertIs(guide, ui._install_guide)
        ui.set_status(value="12.00", message="请先安装 Edge 扩展。", error=True)
        ui._mode.set("webview")
        ui._mode_changed()
        self.assertFalse(guide.winfo_exists())
        self.assertFalse(ui.show_installation_guide(Path("example"), "edge://extensions/"))
        self.assertNotIn("扩展", ui._message.get())
        self.assertEqual(ui._reading.get(), "12.00")
        ui._mode.set("close")
        ui._mode_changed()
        self.assertIn("安装 Edge 扩展", ui._message.get())

    def test_independent_startup_has_no_extension_setup(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        ui = SettingsWindow(root, replace(self.room, independent_webview=True), [], on_save=Mock(),
                            on_refresh=Mock(), on_cancel=Mock(), on_install=Mock(), on_hide=root.withdraw)
        self.assertEqual(ui._mode.get(), "webview")
        self.assertFalse(ui._extension_setup.winfo_manager())
        self.assertFalse(ui._background_settings.winfo_manager())
        self.assertIn("内置窗口", ui._mode_hint.get())
