"""Coordinate quarter-hour refreshes, the settings window and the notification icon."""

import ctypes
from ctypes import wintypes
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import secrets
import sqlite3
import time
import tkinter as tk
from tkinter import messagebox

from . import edge, store
from .auto_login import SavedLogin
from .config import Config, app_dir, load_config, parse_threshold, save_config, validate_student
from .settings_ui import SettingsWindow
from .webview_session import WebViewSession
from .windows import WindowsShell, edge_window_open, enable_dpi_awareness, get_autostart, list_monitors, set_autostart


LOGIN_STOPPED = "自动登录未完成，已暂停。点“立即查询”手动验证，或在“自动登录”中更新密码。"


def quarter_slot(timestamp):
    local = datetime.fromtimestamp(timestamp)
    return (local.date(), local.hour, local.minute // 15)


def query_key(config):
    fields = json.dumps(config.query_fields(), ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(fields).hexdigest()


class Instance:
    def __init__(self, background):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateEventW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        self.api.CreateEventW.restype = wintypes.HANDLE
        self.api.SetEvent.argtypes = self.api.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.api.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        suffix = hashlib.sha256(str(app_dir()).casefold().encode()).hexdigest()[:16]
        self.event = self.api.CreateEventW(None, False, False, f"Local\\ECNUDormElectricity-{suffix}")
        if not self.event:
            raise ctypes.WinError(ctypes.get_last_error())
        self.existing = ctypes.get_last_error() == 183
        if self.existing and not background:
            self.api.SetEvent(self.event)

    def wake_requested(self):
        return self.api.WaitForSingleObject(self.event, 0) == 0

    def close(self):
        self.api.CloseHandle(self.event)


class Desktop:
    def __init__(self, root, instance, background, refresh_on_start=True):
        self.root = root
        self.instance = instance
        self.token = None
        self.catalog_deadline = None
        self.launched_at = None
        self.timer = None
        self.value = None
        self.updated = ""
        self.message = ""
        self.error = False
        self.closed = False
        monitors = list_monitors()
        try:
            self.config = load_config()
        except ValueError as exc:
            self.config = Config()
            self.message, self.error = str(exc), True
        if not self.config.room:
            self.config = replace(self.config, independent_webview=True)
            if monitors:
                preferred = next((m for m in monitors if not m.primary), monitors[0])
                self.config = replace(self.config, monitor_id=preferred.id)
        self.config = replace(self.config, autostart=get_autostart())
        self.webview = WebViewSession()
        self.extension = None if self.config.independent_webview else edge.prepare_bridge()
        store.clear_jobs()
        self.paused = store.get_setting(self.pause_key, "")
        self.login = SavedLogin(self.config.student_id)
        self.login_eligible = False
        self.ui = SettingsWindow(root, self.config, [(m.id, m.label) for m in monitors],
                                 on_save=self.save, on_refresh=self.manual, on_cancel=self.cancel, on_install=self.install,
                                 on_hide=root.withdraw, on_background_settings=self.background_settings,
                                 on_catalog=self.load_catalog, on_options=self.request_options,
                                 on_preview=self.preview_alert, on_save_login=self.save_login,
                                 on_forget_login=self.forget_login)
        self.shell = WindowsShell(root, self.ui.show, self.manual, self.close)
        self.shell.set_monitor(self.config.monitor_id)
        self.slot = quarter_slot(time.time())
        if self.config.room:
            cached = store.get_setting("reading", {})
            if cached.get("room_key") == query_key(self.config):
                self.value, self.updated = cached["value"], cached["updated"]
                self.login_eligible = (self.config.independent_webview and store.valid_reading(self.value)
                                       and cached.get("webview", True) is True)
            if self.paused:
                self.message, self.error = self.paused, True
        self.render()
        if not background or not self.config.room:
            self.ui.show()
        # In background-only mode the extension picks up jobs on the quarter hour.
        if self.config.room and refresh_on_start and not self.config.background_query:
            self.begin(False)
        self.timer = root.after(650, self.tick)

    def render(self):
        low = self.low_power
        self.ui.set_status(self.value, self.updated, self.message, busy=bool(self.token), error=self.error,
                           low_power=low)
        self.ui.set_login_state(self.login.enabled, self.login_eligible,
                                bool(self.token) or self.catalog_deadline is not None,
                                blocked=self.login.blocked and not self.login.pending)
        text = "尚无读数" if self.value is None else f"{self.value} 度 · {self.updated}"
        if low:
            text = "电量偏低 · " + text
        self.shell.update_reading(self.value, f"宿舍电量 {self.config.room}\n{text}\n{self.message}".strip())

    @property
    def low_power(self):
        limit = self.config.alert_limit
        return limit is not None and store.valid_reading(self.value) and Decimal(self.value) < limit

    def preview_alert(self, threshold):
        # A preview never reads the portal or changes the real alert state.
        example = max(Decimal(0), parse_threshold(threshold) - Decimal("0.1"))
        return self.shell.notify_low_power(format(example, "f"), threshold, preview=True)

    def check_alert(self, room_key):
        """Only a fresh successful reading can start or end a low-power episode."""
        previous = store.get_setting("low_power_alert")
        if not self.low_power:
            if previous is not None:
                store.set_setting("low_power_alert", None)
            return True
        threshold = format(self.config.alert_limit.normalize(), "f")
        current = {"room_key": room_key, "threshold": threshold}
        if previous == current:
            return True
        if not self.shell.notify_low_power(self.value, threshold):
            return False
        store.set_setting("low_power_alert", current)
        return True

    @property
    def pause_key(self):
        return "webview_pause_reason" if self.config.independent_webview else "edge_pause_reason"

    def install(self):
        if self.extension is None:
            self.extension = edge.prepare_bridge()
        created = self.ui.show_installation_guide(self.extension, edge.EXTENSIONS_URL)
        if not created:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(str(self.extension))
            self.message = "扩展目录已复制。请在 Edge 里选择整个扩展文件夹。"
            self.error = False
        except tk.TclError:
            self.message = "请从安装指引中复制扩展目录。"
            self.error = False
        try:
            edge.show_installation()
        except OSError as exc:
            self.message, self.error = str(exc), True
        self.render()

    def background_settings(self):
        try:
            edge.show_background_settings()
        except OSError as exc:
            self.message, self.error = str(exc), True
            self.render()

    def load_catalog(self, student_id):
        # Listing is a separate interactive session, never a claimable Edge
        # job. No balance, pause reason or saved selection changes here.
        if self.token or self.catalog_deadline is not None:
            self.ui.end_catalog()
            return
        try:
            validate_student(student_id)
            self.webview.begin_catalog(secrets.token_hex(16), student_id)
        except (OSError, ValueError, RuntimeError) as exc:
            self.stop_catalog(str(exc), error=True)
            return
        self.catalog_deadline = time.monotonic() + 300
        self.message, self.error = "正在加载寝室列表。如需登录，请在内置窗口完成验证。", False
        self.render()

    def request_options(self, path):
        if self.catalog_deadline is None:
            return
        try:
            self.webview.request_options(path)
        except (OSError, ValueError, RuntimeError) as exc:
            self.stop_catalog(str(exc), error=True)
            return
        self.catalog_deadline = time.monotonic() + 45

    def poll_catalog(self):
        if time.monotonic() >= self.catalog_deadline:
            self.stop_catalog("选择寝室已超时。请重新从学校加载。", error=True)
            return
        outcome = self.webview.poll()
        if not outcome:
            return
        status, data = outcome
        if status == "options":
            path, options = data
            if not self.ui.show_options(path, options):
                self.stop_catalog("学校选项与当前选择不一致，请重新加载。", error=True)
                return
            self.catalog_deadline = time.monotonic() + 300
            self.message = "已连接校园平台。保存后才会切换寝室。"
            self.render()
        elif status == "cancelled":
            self.stop_catalog("已取消选择，原寝室设置未变。")
        else:
            self.stop_catalog(data if status == "error" else "读取寝室列表失败，请重新加载。", error=True)

    def stop_catalog(self, message, *, error=False):
        self.release_browser(self.config)
        self.catalog_deadline = None
        self.ui.end_catalog()
        self.message, self.error = message, error
        self.render()

    def release_browser(self, config):
        if config.independent_webview and self.webview.uses_account(config.student_id):
            self.webview.idle()
        else:
            self.webview.close()

    def save_login(self, password):
        if (self.token or self.catalog_deadline is not None or not self.config.independent_webview
                or not (self.login_eligible or self.login.enabled)):
            return False
        try:
            self.login.save(password)
        except (OSError, ValueError, sqlite3.Error):
            self.render()
            messagebox.showerror("无法启用自动登录", "请检查输入和 Windows 凭据管理器，再重试。", parent=self.root)
            return False
        self.paused = ""
        self.message = "自动登录已启用。下次后台查询需要登录时将尝试一次。"
        self.error = False
        self.render()
        return True

    def forget_login(self):
        if self.token or self.catalog_deadline is not None:
            return False
        try:
            self.login.forget()
        except (OSError, sqlite3.Error):
            self.render()
            messagebox.showerror("无法删除密码", "请检查 Windows 凭据管理器和本地设置后重试。", parent=self.root)
            return False
        self.message = "已删除本机保存的密码。" + ("请点“立即查询”恢复查询。" if self.paused else "")
        self.error = False
        self.render()
        return True

    def save(self, config):
        different_room = not self.config.room or query_key(config) != query_key(self.config)
        account_changed = self.config.student_id != config.student_id
        backend_changed = self.config.independent_webview != config.independent_webview
        if backend_changed and not config.independent_webview and self.extension is None:
            self.extension = edge.prepare_bridge()
        old_startup = get_autostart()
        set_autostart(config.autostart)
        try:
            save_config(config)
            if account_changed and self.login.enabled:
                try:
                    self.login.forget()
                except (OSError, sqlite3.Error) as exc:
                    save_config(self.config)
                    raise OSError("无法移除原学号的密码，请先在“自动登录”中关闭并删除密码。") from exc
        except (OSError, ValueError):
            set_autostart(old_startup)
            raise
        if self.catalog_deadline is not None or different_room or backend_changed:
            self.release_browser(config)
        if self.catalog_deadline is not None:
            self.catalog_deadline = None
            self.message, self.error = self.paused or "设置已保存。", bool(self.paused)
        if different_room or backend_changed:
            store.clear_jobs()
            self.token = None
            self.login.finish(False)
            self.login_eligible = False
            if account_changed:
                self.login = SavedLogin(config.student_id)
        if different_room or config.alert_limit != self.config.alert_limit:
            store.set_setting("low_power_alert", None)
        self.config = config
        if different_room or backend_changed:
            self.paused = ""
            store.set_setting(self.pause_key, "")
        if different_room:
            self.value = None
            self.updated = ""
            store.set_setting("reading", {})
        self.shell.set_monitor(config.monitor_id)
        if different_room or backend_changed:
            self.message = ("已保存。点“立即查询”，在内置窗口确认校园登录。" if config.independent_webview
                            else "已保存。安装 Edge 扩展后，点击“立即查询”。")
            self.error = False
            if config.independent_webview or store.extension_ready():
                self.root.after_idle(self.manual)
        self.render()

    def manual(self):
        if not self.config.room:
            self.ui.show()
            return
        self.begin(True)

    def cancel(self, *, browser_closed=False):
        if self.catalog_deadline is not None:
            self.stop_catalog("已取消选择，原寝室设置未变。")
            return
        if not self.token:
            return
        self.webview.idle()
        store.clear_jobs()
        self.token = None
        self.slot = quarter_slot(time.time())
        if self.login.pending:
            self.login.finish(False)
            self.message = "查询已取消。下次自动登录前请更新密码。"
        else:
            self.message = "Edge 已关闭，本次查询已结束。" if browser_closed else "已取消本次查询。"
        self.error = False
        self.render()

    def begin(self, interactive):
        if self.catalog_deadline is not None or self.token or not self.config.room or (self.paused and not interactive):
            return
        if not interactive and not self.config.independent_webview and not store.extension_ready():
            self.message = "请先安装 Edge 扩展，再点击“立即查询”。"
            self.render()
            return
        self.token = store.start_job(self.config, interactive)
        self.interactive = interactive
        self.background_only = not interactive and self.config.background_query
        self.started = time.time()
        self.browser_missing_since = None
        self.launched_at = None
        self.message = "正在打开 Edge，如需登录，请确认通行密钥。" if interactive else "正在等待 Edge 查询…"
        self.error = False
        if self.config.independent_webview:
            self.message = "正在打开内置校园登录窗口…" if interactive else "正在后台查询校园电量…"
            try:
                if not interactive and self.login.enabled and not self.login.blocked:
                    self.webview.begin(self.token, self.config, False, authorize_login=self.login.authorize)
                else:
                    self.webview.begin(self.token, self.config, interactive)
            except (OSError, ValueError) as exc:
                self.finish(str(exc), True, pause=True)
        elif interactive:
            self.launch()
        self.render()

    def launch(self):
        try:
            edge.launch_query(self.token)
            self.launched_at = time.time()
        except OSError as exc:
            self.finish(str(exc), True, pause=True)

    def finish(self, message, error, pause=False):
        if self.login.pending:
            self.login.finish(False)
            message, error, pause = LOGIN_STOPPED, True, True
        self.webview.idle()
        store.clear_jobs()
        self.token = None
        self.message, self.error = message, error
        if pause or not error:
            self.paused = message if pause else ""
            store.set_setting(self.pause_key, self.paused)
        self.render()

    def poll(self, now):
        job = store.job_state(self.token)
        if not job:
            self.finish("查询已中断，请点击“立即查询”重试。", True)
            return
        status = job["status"]
        if self.config.independent_webview and now < job["expires"]:
            outcome = self.webview.poll()
            if not outcome:
                if self.webview.origin:
                    progress = self.webview.progress()
                    if progress != self.message:
                        self.message = progress
                        self.render()
                return
            status, value = outcome
            if status != "done":
                self.finish(value, status != "cancelled", pause=status == "login_required")
                return
            job["value"] = value
        if status == "done":
            self.login.finish(True)
            self.value = job["value"]
            self.updated = datetime.now().strftime("%Y-%m-%d %H:%M")
            room_key = query_key(self.config)
            self.login_eligible = self.config.independent_webview
            store.set_setting("reading", {"room_key": room_key, "value": self.value,
                                          "webview": self.config.independent_webview,
                                          "updated": self.updated})
            message = "查询成功，下次将在整刻自动更新。"
            if not self.check_alert(room_key):
                message = "电量偏低，Windows 通知发送失败。下次查询时会重试。"
            self.finish(message, False)
        elif status == "error":
            self.finish(job["value"], True, pause=job["error_code"] == "login_required")
        elif now >= job["expires"]:
            self.finish("查询超时。请检查校园缴费页面或通行密钥提示，然后重试。", True)
        elif status == "pending":
            if self.background_only:
                # The background worker wakes on its quarter-hour alarm. If Edge is
                # unavailable, the next slot can retry without bringing a window up.
                if now - self.started >= 90 and store.discard_pending(self.token):
                    self.token = None
                    self.message = "本次后台查询未被 Edge 接收。请检查后台运行设置，下个整刻将重试。"
                    self.error = True
                    self.render()
                return
            if self.launched_at is None and now - self.started >= 35:
                self.launch()
            elif self.launched_at is not None and now - self.launched_at >= 40:
                store.set_extension_ready(False)
                self.finish("Edge 扩展未响应。请在保存通行密钥的个人资料中启用扩展后重试。",
                            True, pause=True)
        elif status == "running":
            # Edge can service a scheduled query with no visible window.
            if self.interactive and edge_window_open() is False:
                stamp = time.monotonic()
                if self.browser_missing_since is None:
                    self.browser_missing_since = stamp
                elif stamp - self.browser_missing_since >= 4:
                    self.cancel(browser_closed=True)
                    return
            else:
                self.browser_missing_since = None
            if self.message.startswith("正在等待 "):
                self.message = "正在读取校园缴费页面…"
                self.render()

    def tick(self):
        try:
            if self.instance.wake_requested():
                self.ui.show()
            now = time.time()
            if self.catalog_deadline is not None:
                self.poll_catalog()
            elif self.token:
                self.poll(now)
            slot = quarter_slot(now)
            if slot != self.slot:
                self.slot = slot
                self.begin(False)
        except (OSError, sqlite3.Error) as exc:
            self.message, self.error = f"无法访问本地查询状态：{exc}", True
            self.render()
        finally:
            if not self.closed:
                interval = 150 if self.catalog_deadline is not None else (900 if self.token else 1000)
                self.timer = self.root.after(interval, self.tick)

    def close(self):
        self.closed = True
        if self.timer:
            self.root.after_cancel(self.timer)
        try:
            self.webview.close()
            store.clear_jobs()
        finally:
            self.shell.close()
            self.root.destroy()


def run(background=False, refresh_on_start=True):
    try:
        if edge.use_desktop_session(background):
            return
    except OSError as exc:
        ctypes.windll.user32.MessageBoxW(None, str(exc), "宿舍电量启动失败", 0x10)
        return
    instance = Instance(background)
    try:
        if instance.existing:
            return
        enable_dpi_awareness()
        root = tk.Tk()
        root.withdraw()
        try:
            Desktop(root, instance, background, refresh_on_start)
        except (OSError, sqlite3.Error, ValueError) as exc:
            messagebox.showerror("宿舍电量启动失败", str(exc), parent=root)
            root.destroy()
            return
        root.mainloop()
    finally:
        instance.close()
