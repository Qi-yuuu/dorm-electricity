"""Exercise the opt-in UI without using campus pages or the Windows credential store."""

import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from dorm_electricity.config import Config
from dorm_electricity.settings_ui import SettingsWindow, _PasswordDialog


class LoginSettingsTests(unittest.TestCase):
    def setUp(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        # Build the real dialog and its controls, but never display a prompt or
        # block the test suite waiting for someone to type a password.
        for method in ("wm_deiconify", "wait_visibility", "grab_set", "wait_window"):
            self.enterContext(patch.object(_PasswordDialog, method))
        self.save = Mock(return_value=True)
        self.forget = Mock(return_value=True)
        self.config = Config("00001", "测试区", "示例楼", "2", "201", independent_webview=True)
        self.ui = SettingsWindow(root, self.config, [], on_save=Mock(), on_install=Mock(), on_cancel=Mock(),
                                 on_hide=Mock(), on_refresh=Mock(), on_save_login=self.save,
                                 on_forget_login=self.forget)

    def open_dialog(self):
        self.ui._login_edit.invoke()
        return next(w for w in self.ui.root.winfo_children() if isinstance(w, _PasswordDialog))

    def test_opt_in_and_replace_do_not_edit_normal_settings(self):
        ui = self.ui
        self.assertTrue(ui._login_edit.instate(["disabled"]))
        self.assertTrue(ui._login_delete.instate(["disabled"]))
        ui.set_login_state(False, True, False)
        dialog = self.open_dialog()
        self.assertEqual(dialog._student_id, self.config.student_id)
        self.assertTrue(dialog._password["show"])
        with patch("tkinter.messagebox.showwarning") as warning:
            dialog.ok()
            warning.assert_called_once()
        self.save.assert_not_called()
        dialog._password.insert(0, " synthetic sample ")
        dialog.ok()
        self.save.assert_called_once_with(" synthetic sample ")
        self.assertFalse(dialog.winfo_exists())
        self.assertIsNone(dialog.result)
        self.assertIn("已开启", ui._login_status["text"])
        ui.set_login_state(True, False, False, blocked=True)
        self.assertIn("更新密码", ui._login_hint["text"])
        dialog = self.open_dialog()
        self.assertEqual(dialog._password.get(), "")
        dialog._password.insert(0, "replacement")
        dialog.ok()
        self.save.assert_called_with("replacement")
        self.assertEqual(ui._draft(), self.config)
        ui._save.assert_not_called()

    def test_cancel_and_storage_failure_keep_login_off(self):
        ui = self.ui
        ui.set_login_state(False, True, False)
        dialog = self.open_dialog()
        dialog._password.insert(0, "discard")
        dialog.cancel()
        self.save.assert_not_called()
        self.save.return_value = False
        dialog = self.open_dialog()
        dialog._password.insert(0, "discard")
        dialog.ok()
        self.assertIn("未开启", ui._login_status["text"])
        self.assertTrue(ui._login_delete.instate(["disabled"]))

    def test_unsaved_account_mode_and_query_race(self):
        ui = self.ui
        ui.set_login_state(True, True, False)
        ui._fields["student_id"].set("00002")
        self.assertIn("删除", ui._message.get())
        self.assertTrue(ui._login_edit.instate(["disabled"]))
        self.assertTrue(ui._login_delete.instate(["disabled"]))
        ui._fields["student_id"].set(self.config.student_id)
        dialog = self.open_dialog()
        dialog._password.insert(0, "discard")
        ui.set_login_state(True, True, True)
        with patch("tkinter.messagebox.showwarning") as warning:
            dialog.ok()
            warning.assert_called_once()
        self.save.assert_not_called()
        ui.set_login_state(True, True, False)
        ui._mode.set("close")
        ui._mode_changed()
        self.assertTrue(ui._login_edit.instate(["disabled"]))
        self.assertTrue(ui._login_delete.instate(["disabled"]))

    def test_can_forget_in_edge_mode_even_without_a_cached_reading(self):
        ui = self.ui
        ui._mode.set("close")
        ui._mode_changed()
        ui._save_button.invoke()
        ui.set_login_state(True, False, False)
        self.assertTrue(ui._login_edit.instate(["disabled"]))
        with patch("tkinter.messagebox.askyesno", side_effect=[False, True]):
            ui._login_delete.invoke()
            self.forget.assert_not_called()
            ui._login_delete.invoke()
        self.forget.assert_called_once_with()
        self.assertTrue(ui._login_delete.instate(["disabled"]))
        self.assertIn("未开启", ui._login_status["text"])


if __name__ == "__main__":
    unittest.main()
