"""Exercise the live four-level chooser without a browser or a real account."""

import os
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from dorm_electricity import desktop, store
from dorm_electricity.config import Config, DORM_FIELDS, load_config, save_config


class DormCatalogTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=directory))
        self.enterContext(patch.object(desktop, "get_autostart", return_value=False))
        self.enterContext(patch.object(desktop, "set_autostart"))
        self.enterContext(patch.object(desktop, "list_monitors", return_value=[]))
        self.enterContext(patch.object(desktop, "WindowsShell"))
        self.enterContext(patch.object(desktop.edge, "prepare_bridge"))
        self.engine = self.enterContext(patch.object(desktop, "WebViewSession")).return_value
        self.engine.uses_account.return_value = True
        self.engine.poll.return_value = None
        self.old = Config("00001", "普陀校外公寓", "同普路1号楼", "4", "1403", independent_webview=True)
        self.new = Config("00001", "普陀校内宿舍", "中北3舍", "1", "3104", independent_webview=True)

    def start(self, saved=True):
        if saved:
            save_config(self.old)
            store.set_setting("reading", {"room_key": desktop.query_key(self.old),
                                          "value": "33.3", "updated": "10:15"})
        root = tk.Tk()
        root.withdraw()
        self.app = desktop.Desktop(root, Mock(), background=True, refresh_on_start=False)
        self.addCleanup(self.app.close)
        self.ui = self.app.ui
        tabs = self.ui._tabs
        self.assertEqual(tabs.tab(0, "text").strip(), "寝室")
        self.assertEqual(tabs.tab(self.ui._login_tab, "text").strip(), "自动登录")
        self.assertEqual(self.ui._student.master.master, self.ui._login_tab)
        self.assertTrue(all(box.master == self.ui._dorm_tab for box in self.ui._boxes.values()))
        if not saved:
            self.assertEqual(self.ui._mode.get(), "webview")
            self.assertEqual(tabs.select(), str(self.ui._login_tab))
            tabs.select(self.ui._dorm_tab)
            self.ui._catalog_button.invoke()
            self.assertEqual(tabs.select(), str(self.ui._login_tab))
            self.assertIn("学号", self.ui._login_hint["text"])
            self.engine.begin_catalog.assert_not_called()
            self.ui._fields["student_id"].set(self.new.student_id)
            self.ui._choose_room.invoke()
        else:
            self.assertEqual(tabs.select(), str(self.ui._dorm_tab))
            self.ui._catalog_button.invoke()
        self.assertEqual(tabs.select(), str(self.ui._dorm_tab))
        self.assertTrue(self.ui._choose_room.instate(["disabled"]))
        self.engine.begin_catalog.assert_called_once()
        self.assertEqual(self.engine.begin_catalog.call_args.args[1], self.new.student_id)
        self.assertTrue(self.ui._student.instate(["readonly"]))
        self.assertTrue(self.ui._save_button.instate(["disabled"]))
        self.assertTrue(self.ui._refresh.instate(["disabled"]))
        self.app.begin(False)
        self.app.manual()
        self.engine.begin.assert_not_called()
        self.assertIsNone(self.app.token)

    def receive(self, path, options):
        self.engine.poll.return_value = ("options", (path, options))
        self.app.poll_catalog()
        self.engine.poll.return_value = None

    def fill(self):
        path = ()
        for key, options in zip(DORM_FIELDS, (
            ("剑川路公寓", "普陀校内宿舍"), ("中北3舍", "中北2舍"), ("1", "2"), ("3104", "3106", "3112")
        )):
            self.receive(path, options)
            self.assertEqual(self.ui._boxes[key]["values"], options)
            self.assertTrue(self.ui._boxes[key].instate(["readonly"]))
            value = getattr(self.new, key)
            self.ui._boxes[key].set(value)
            self.ui._select(key)
            path += (value,)
            if key != "room":
                self.engine.request_options.assert_called_with(path)
                self.assertTrue(self.ui._save_button.instate(["disabled"]))
        self.assertTrue(self.ui._save_button.instate(["!disabled"]))
        self.engine.begin.assert_not_called()

    def test_first_room_keeps_profile_until_saved_query(self):
        self.start(saved=False)
        self.fill()
        self.assertEqual(load_config(), Config())
        self.ui._save_button.invoke()
        self.assertEqual(load_config(), self.new)
        self.assertIsNone(self.app.catalog_deadline)
        self.engine.close.assert_not_called()
        self.app.root.update_idletasks()
        self.engine.begin.assert_called_once_with(self.app.token, self.new, True)
        self.assertEqual(self.ui._catalog_button["text"], "从学校加载")
        self.assertTrue(self.ui._choose_room.instate(["disabled"]))
        self.app.cancel()
        self.assertTrue(self.ui._choose_room.instate(["!disabled"]))

    def test_change_area_and_cancel_preserves_previous_reading(self):
        self.start()
        self.fill()
        self.ui._boxes["area"].set("剑川路公寓")
        self.ui._select("area")
        self.engine.request_options.assert_called_with(("剑川路公寓",))
        for key in DORM_FIELDS[1:]:
            self.assertEqual(self.ui._fields[key].get(), "")
            self.assertTrue(self.ui._boxes[key].instate(["disabled"]))
        self.ui._catalog_button.invoke()
        self.assertIsNone(self.app.catalog_deadline)
        self.assertEqual(self.ui._draft(), self.old)
        self.assertEqual(load_config(), self.old)
        self.assertEqual(self.app.value, "33.3")
        self.engine.begin.assert_not_called()
        self.assertFalse(self.ui.show_options(("剑川路公寓",), ("迟到的楼栋",)))

    def test_save_clears_cached_reading(self):
        self.start()
        self.fill()
        self.ui._save_button.invoke()
        self.assertEqual(load_config(), self.new)
        self.assertIsNone(self.app.value)
        self.assertEqual(store.get_setting("reading"), {})
        self.app.root.update_idletasks()
        self.engine.begin.assert_called_once_with(self.app.token, self.new, True)

    def test_timeout_and_mismatched_answer_never_overwrite(self):
        self.start()
        self.app.catalog_deadline = time.monotonic() - 1
        self.app.poll_catalog()
        self.assertIn("超时", self.app.message)
        self.ui._catalog_button.invoke()
        self.receive(("错误的区域",), ("错误的楼栋",))
        self.assertIsNone(self.app.catalog_deadline)
        self.assertTrue(self.app.error)
        self.assertEqual(self.ui._draft(), self.old)
        self.assertEqual(self.app.value, "33.3")
        self.engine.begin.assert_not_called()


if __name__ == "__main__":
    unittest.main()
