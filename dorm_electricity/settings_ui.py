"""Chinese desktop settings window for the dorm electricity reader."""

import os
import tkinter as tk
from collections.abc import Callable, Sequence
from sqlite3 import Error as DatabaseError
from tkinter import messagebox, simpledialog, ttk

from .config import DORM_FIELDS, Config, parse_threshold, validate_student


MODE_HINTS = {
    "webview": "首次点“立即查询”，在内置窗口用微信、账号密码或通行密钥登录。查询成功后可在“自动登录”中保存密码。普通 Edge 可以完全退出。",
    "close": "成功后关闭程序的查询页。若它是最后一页，Edge 窗口也会关闭。",
    "keep": "只剩查询页时保留一个等待页。可以手动最小化窗口。",
    "background": "请先授权，再到 edge://settings/system 开启关窗后继续运行后台扩展和应用。无普通窗口时，查询会短暂使用最小化窗口。彻底退出 Edge 或关机后停止更新，登录过期需手动验证。",
}


class _PasswordDialog(simpledialog.Dialog):
    """Collect a new password once, without keeping a result on the dialog or in Config."""

    def __init__(self, parent, student_id, save):
        self._student_id = student_id
        self._save = save
        super().__init__(parent, "设置校园自动登录")

    def body(self, master):
        self.resizable(False, False)
        panel = ttk.Frame(master, padding=(12, 8))
        panel.pack()
        ttk.Label(panel, text=f"校园账号   {self._student_id}", wraplength=360).pack(anchor="w")
        ttk.Label(panel, text="统一登录中心密码").pack(anchor="w", pady=(12, 4))
        self._password = ttk.Entry(panel, show="●", exportselection=False, width=32)
        self._password.pack(fill="x")
        ttk.Label(panel, text="学号和密码将保存在这台电脑的 Windows 凭据管理器中。仅在本人使用的 Windows 账户下启用。",
                  style="DormHint.TLabel", wraplength=360).pack(anchor="w", pady=(10, 0))
        return self._password

    def buttonbox(self):
        row = ttk.Frame(self)
        row.pack(anchor="e", padx=16, pady=(0, 12))
        ttk.Button(row, text="取消", command=self.cancel).pack(side="left", padx=(0, 6))
        ttk.Button(row, text="保存并启用", command=self.ok, default="active").pack(side="left")
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def validate(self):
        if not self._password.index("end"):
            messagebox.showwarning("还没有填写密码", "请输入统一登录中心密码。", parent=self)
            return False
        return True

    def apply(self):
        password = self._password.get()
        self._password.delete(0, "end")
        self._save(password)


class SettingsWindow:
    def __init__(
        self, root: tk.Tk, config: Config, monitors: Sequence[tuple[str, str]], *,
        on_save: Callable[[Config], None], on_refresh: Callable[[], None], on_cancel: Callable[[], None],
        on_install: Callable[[], None], on_hide: Callable[[], None],
        on_background_settings: Callable[[], None] | None = None,
        on_catalog: Callable[[str], None] | None = None,
        on_options: Callable[[tuple[str, ...]], None] | None = None,
        on_preview: Callable[[str], bool] | None = None,
        on_save_login: Callable[[str], bool] | None = None,
        on_forget_login: Callable[[], bool] | None = None,
    ):
        self.root = root
        self._saved = config
        self._save = on_save
        self._busy = False
        self._catalog = False
        self._loading = False
        self._choices = {}
        self._load_catalog = on_catalog
        self._request_options = on_options
        self._cancel = on_cancel
        self._preview = on_preview
        self._save_login = on_save_login
        self._forget_login = on_forget_login
        self._login_enabled = self._login_eligible = self._login_busy = self._login_blocked = False
        self._current_message = ""
        self._current_error = False
        self._install_guide = None
        self.root.title("华东师大 · 宿舍电量")
        self.root.resizable(True, False)
        self.root.protocol("WM_DELETE_WINDOW", on_hide)

        self._fields = {
            k: tk.StringVar(root, getattr(config, k))
            for k in ("student_id", *DORM_FIELDS)
        }
        self._autostart = tk.BooleanVar(root, config.autostart)
        self._alert_enabled = tk.BooleanVar(root, config.alert_enabled)
        self._alert_threshold = tk.StringVar(root, config.alert_threshold)
        initial_mode = "close"
        if config.independent_webview:
            initial_mode = "webview"
        elif config.keep_edge_open:
            initial_mode = "keep"
        elif config.background_query:
            initial_mode = "background"
        self._mode = tk.StringVar(root, initial_mode)
        self._mode_hint = tk.StringVar(root, MODE_HINTS[initial_mode])
        self._monitor_choices = [("", "仅显示通知区域图标"), *monitors]
        if config.monitor_id and config.monitor_id not in dict(self._monitor_choices):
            self._monitor_choices.append((config.monitor_id, "上次选择的显示器（已断开）"))
        style = ttk.Style(root)
        style.configure("DormHint.TLabel", foreground="#525e68")
        style.configure("DormError.TLabel", foreground="#ad3829")

        main = ttk.Frame(root, padding=(18, 14, 18, 12))
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)

        card = tk.Frame(main, bg="#174d46", padx=16, pady=10)
        card.grid(row=0, column=0, sticky="ew")
        card.columnconfigure(0, weight=1)
        self._reading_label = tk.StringVar(root)
        self._reading = tk.StringVar(root, "—")
        self._time = tk.StringVar(root, "等待首次查询")
        card_options = {"background": "#174d46", "foreground": "#ebf6f1", "anchor": "w"}
        tk.Label(card, textvariable=self._reading_label, **card_options).grid(row=0, column=0, sticky="w")
        self._warning = tk.StringVar(root)
        tk.Label(card, textvariable=self._warning, bg="#174d46", fg="#ffda8c").grid(
            row=0, column=1, sticky="e")
        reading_row = tk.Frame(card, bg="#174d46")
        reading_row.grid(row=1, column=0, sticky="w")
        tk.Label(reading_row, textvariable=self._reading, font=("Segoe UI", 26, "bold"),
                 **card_options).pack(side="left")
        tk.Label(reading_row, text="度", **card_options).pack(side="left", anchor="s", pady=7)
        self._refresh = ttk.Button(card, text="立即查询", command=lambda: on_cancel() if self._busy else on_refresh())
        self._refresh.grid(row=1, column=1, padx=(18, 0))
        tk.Label(card, textvariable=self._time, **card_options).grid(row=2, column=0, columnspan=2, sticky="w")
        self._set_reading_label()

        self._message = tk.StringVar(root)
        self._status = ttk.Label(main, textvariable=self._message, style="DormHint.TLabel",
                                 justify="left", wraplength=450)
        self._status.grid(row=1, column=0, sticky="w", pady=(7, 8))

        self._tabs = tabs = ttk.Notebook(main)
        tabs.grid(row=2, column=0, sticky="ew")
        self._dorm_tab = dorm = ttk.Frame(tabs, padding=(12, 10))
        display = ttk.Frame(tabs, padding=(12, 10))
        alerts = ttk.Frame(tabs, padding=(14, 14))
        self._login_tab = login = ttk.Frame(tabs, padding=(14, 14))
        tabs.add(dorm, text="  寝室  ")
        tabs.add(display, text="  显示与启动  ")
        tabs.add(alerts, text="  低电量提醒  ")
        tabs.add(login, text="  自动登录  ")
        if not config.student_id:
            tabs.select(login)
        dorm.columnconfigure(1, weight=1)
        display.columnconfigure(0, weight=1)

        self._boxes = {}
        for row, (key, label) in enumerate((
            ("area", "缴费区域"), ("building", "缴费楼栋"),
            ("floor", "缴费楼层"), ("room", "缴费房间"),
        )):
            ttk.Label(dorm, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=3)
            field = ttk.Combobox(dorm, textvariable=self._fields[key], state="readonly")
            self._boxes[key] = field
            field.bind("<<ComboboxSelected>>", lambda _event, key=key: self._select(key))
            field.grid(row=row, column=1, sticky="ew", pady=3)
        chooser = ttk.Frame(dorm)
        chooser.grid(row=len(DORM_FIELDS), column=0, columnspan=2, sticky="ew", pady=(9, 2))
        chooser.columnconfigure(1, weight=1)
        self._catalog_button = ttk.Button(chooser, command=self._toggle_catalog)
        self._catalog_button.grid(row=0, column=0, sticky="w")
        self._hint = tk.StringVar(root)
        ttk.Label(chooser, textvariable=self._hint, style="DormHint.TLabel", wraplength=290).grid(
            row=0, column=1, sticky="w", padx=(12, 0))

        ttk.Label(display, text="任务栏电量显示位置").grid(row=0, column=0, sticky="w", pady=(2, 4))
        self._monitor = ttk.Combobox(display, state="readonly", values=[
            label for _, label in self._monitor_choices
        ])
        self._monitor.current(next(i for i, (key, _) in enumerate(self._monitor_choices)
                                   if key == config.monitor_id))
        self._monitor.grid(row=1, column=0, sticky="ew")
        self._monitor.bind("<<ComboboxSelected>>", lambda _: self._edited())
        ttk.Label(display, text="在所选屏幕的任务栏上显示闪电图标和剩余度数。空间不足时请查看托盘图标。",
                  style="DormHint.TLabel", wraplength=440).grid(row=2, column=0, sticky="w", pady=(5, 13))
        ttk.Checkbutton(display, text="登录 Windows 后自动启动", variable=self._autostart,
                        command=self._edited).grid(row=3, column=0, sticky="w")
        ttk.Label(display, text="每小时的 00、15、30、45 分自动查询。", style="DormHint.TLabel").grid(
            row=4, column=0, sticky="w", pady=(7, 0))
        ttk.Label(display, text="查询模式").grid(row=5, column=0, sticky="w", pady=(10, 3))
        modes = ttk.Frame(display)
        modes.grid(row=6, column=0, sticky="w")
        choices = (("webview", "独立 WebView2（推荐）"), ("close", "查询后关闭"),
                   ("keep", "保留最后窗口"), ("background", "关窗后台查询"))
        for index, (key, label) in enumerate(choices):
            ttk.Radiobutton(modes, text=label, value=key, variable=self._mode,
                            command=self._mode_changed).grid(row=index // 2, column=index % 2,
                                                              sticky="w", padx=(0, 10))
        ttk.Label(display, textvariable=self._mode_hint, style="DormHint.TLabel", wraplength=390).grid(
            row=7, column=0, sticky="w", pady=(4, 0))
        self._background_settings = ttk.Button(display, text="设置 Edge 后台权限", command=on_background_settings)
        self._background_settings.grid(row=8, column=0, sticky="w", pady=(4, 0))
        if on_background_settings is None:
            self._background_settings.state(["disabled"])
        self._build_alerts(alerts)
        self._build_login(login)

        connect = self._extension_setup = ttk.Frame(main)
        connect.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        connect.columnconfigure(1, weight=1)
        self._install_button = ttk.Button(connect, text="安装 Edge 扩展", command=on_install)
        self._install_button.grid(row=0, column=0, sticky="w")
        ttk.Label(connect, text="此模式使用普通 Edge。首次使用时，请在校园登录所用的个人资料中加载扩展。",
                  style="DormHint.TLabel", wraplength=285).grid(row=0, column=1, sticky="w", padx=(10, 0))
        ttk.Separator(main).grid(row=4, column=0, sticky="ew", pady=(12, 9))
        actions = ttk.Frame(main)
        actions.grid(row=5, column=0, sticky="ew")
        actions.columnconfigure(0, weight=1)
        self._notice = tk.StringVar(root)
        ttk.Label(actions, textvariable=self._notice, style="DormHint.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Button(actions, text="隐藏窗口", command=on_hide).grid(row=0, column=1, padx=(0, 6))
        self._save_button = ttk.Button(actions, text="保存设置", command=self._submit)
        self._save_button.grid(row=0, column=2)
        self._fields["student_id"].trace_add("write", lambda *_: self._edited())
        self._alert_threshold.trace_add("write", lambda *_: self._alert_changed())
        self._update_dorm()
        self._alert_changed()
        self._mode_changed()
        self.set_status()
        self.root.update_idletasks()
        self.root.minsize(self.root.winfo_reqwidth(), 1)

    def _build_login(self, panel):
        account = ttk.Frame(panel)
        account.pack(fill="x")
        ttk.Label(account, text="学号").pack(side="left", padx=(0, 12))
        self._student = ttk.Entry(account, textvariable=self._fields["student_id"], width=20)
        self._student.pack(side="left", fill="x", expand=True)
        self._choose_room = ttk.Button(account, text="选择寝室", command=self._toggle_catalog)
        self._choose_room.pack(side="left", padx=(10, 0))
        self._student.bind("<Return>", lambda _event: self._choose_room.invoke())
        ttk.Separator(panel).pack(fill="x", pady=10)
        self._login_status = ttk.Label(panel)
        self._login_status.pack(anchor="w")
        self._login_hint = ttk.Label(panel, style="DormHint.TLabel", wraplength=388)
        self._login_hint.pack(anchor="w", pady=(5, 10))
        row = ttk.Frame(panel)
        row.pack(anchor="w")
        self._login_edit = ttk.Button(row, command=self._edit_login)
        self._login_edit.pack(side="left", padx=(0, 8))
        self._login_delete = ttk.Button(row, text="关闭并删除密码", command=self._delete_login)
        self._login_delete.pack(side="left")
        ttk.Separator(panel).pack(fill="x", pady=12)
        self._startup_hint = ttk.Label(panel, wraplength=388)
        self._startup_hint.pack(anchor="w")
        ttk.Label(panel, text="密码保存在本机 Windows 凭据管理器中。更换学号会删除旧密码。",
                  style="DormHint.TLabel", wraplength=388).pack(anchor="w", pady=(8, 0))

    def set_login_state(self, enabled: bool, eligible: bool, busy: bool, blocked: bool = False):
        self._login_enabled, self._login_eligible = enabled, eligible
        self._login_busy, self._login_blocked = busy, blocked
        self._update_login(self._draft())

    def _update_login(self, draft):
        saved = self._saved
        enabled = self._login_enabled
        changed = (draft.student_id != saved.student_id or draft.independent_webview != saved.independent_webview
                   or draft.keep_edge_open != saved.keep_edge_open or draft.background_query != saved.background_query)
        busy = self._login_busy or self._busy or self._catalog
        available = saved.student_id and not changed and not busy
        editable = available and saved.independent_webview and (enabled or self._login_eligible)
        self._login_edit.configure(text="更新密码…" if enabled else "启用自动登录…")
        self._login_edit.state(["!disabled"] if editable and self._save_login else ["disabled"])
        self._login_delete.state(["!disabled"] if available and enabled and self._forget_login else ["disabled"])

        paused = enabled and (self._login_blocked or not saved.independent_webview)
        status = "已暂停" if paused else "已开启" if enabled else "未开启"
        self._login_status.configure(text=f"后台自动登录  ·  {status}", style="DormError.TLabel" if paused else "TLabel")
        if busy:
            hint = "查询或选择寝室结束后，可以修改自动登录设置。"
        elif not saved.room:
            hint = "填好学号后点“选择寝室”。首次查询成功后，可按需开启自动登录。"
        elif changed:
            hint = "请先保存学号和查询模式，再设置自动登录。"
        elif not saved.independent_webview:
            hint = "请在“显示与启动”选择独立 WebView2 并保存。普通 Edge 模式不会使用保存的密码。"
        elif paused:
            hint = "请点“立即查询”手动验证。要恢复自动登录，请点“更新密码”重新保存。"
        elif not enabled and not self._login_eligible:
            hint = "先保存学号和寝室，点“立即查询”完成首次查询，再回来启用。"
        else:
            hint = "启用后，后台查询会在登录过期时尝试一次密码登录。遇到额外验证，请点“立即查询”。"
        self._login_hint.configure(text=hint)
        if draft.autostart != saved.autostart:
            startup = "开机自启的更改将在保存设置后生效。"
        elif saved.autostart:
            startup = "登录 Windows 后，程序会自动启动。"
        else:
            startup = "要开机自启，请在“显示与启动”勾选“登录 Windows 后自动启动”并保存。"
        self._startup_hint.configure(text=startup)

    def _edit_login(self):
        student_id = self._saved.student_id

        def save(password):
            # A scheduled query can begin while the dialog is open.
            if self._saved.student_id != student_id or self._login_edit.instate(["disabled"]):
                messagebox.showwarning("密码未保存", "设置已变化或查询已开始，请稍后重试。", parent=self.root)
            elif self._save_login(password):
                self.set_login_state(True, self._login_eligible, self._login_busy)

        _PasswordDialog(self.root, student_id, save)

    def _delete_login(self):
        student_id = self._saved.student_id
        if not messagebox.askyesno("关闭自动登录", f"确定删除本机为学号 {student_id} 保存的校园密码？"
                                   "现有登录会话会保留。", parent=self.root):
            return
        if self._saved.student_id != student_id or self._login_delete.instate(["disabled"]):
            messagebox.showwarning("密码未删除", "设置已变化或查询已开始，请稍后重试。", parent=self.root)
        elif self._forget_login():
            self.set_login_state(False, self._login_eligible, self._login_busy)

    def _build_alerts(self, panel):
        self._alert_switch = ttk.Checkbutton(panel, text="启用低电量提醒", variable=self._alert_enabled,
                                             command=self._alert_changed)
        self._alert_switch.pack(anchor="w")
        row = ttk.Frame(panel)
        row.pack(anchor="w", pady=(14, 6))
        ttk.Label(row, text="剩余电量低于").pack(side="left")
        self._threshold_entry = ttk.Entry(row, textvariable=self._alert_threshold, width=9, justify="center")
        self._threshold_entry.pack(side="left", padx=7)
        ttk.Label(row, text="度时通知我").pack(side="left")
        ttk.Label(panel, text="手动和自动查询都生效。持续低于提醒值只通知一次，电量恢复后再次跌破才会重新提醒。",
                  style="DormHint.TLabel", wraplength=388, justify="left").pack(anchor="w", pady=(3, 12))
        ttk.Separator(panel).pack(fill="x")
        self._preview_button = ttk.Button(panel, text="预览提醒", command=self._preview_alert)
        self._preview_button.pack(anchor="w", pady=(12, 5))
        self._alert_hint = ttk.Label(panel, style="DormHint.TLabel", wraplength=388, justify="left")
        self._alert_hint.pack(anchor="w")

    def _alert_changed(self):
        enabled = self._alert_enabled.get()
        self._threshold_entry.configure(state="normal" if enabled else "disabled")
        self._alert_hint.configure(style="DormHint.TLabel", text="使用示例电量发送 Windows 通知，不查询或更改真实读数。")
        try:
            parse_threshold(self._alert_threshold.get().strip())
        except ValueError as exc:
            if not enabled:
                # A partially edited number must not prevent turning alerts off.
                self._alert_threshold.set(self._saved.alert_threshold)
            else:
                self._alert_hint.configure(text=str(exc), style="DormError.TLabel")
        self._edited()

    def _preview_alert(self):
        threshold = self._alert_threshold.get().strip()
        if self._preview and self._preview(threshold):
            self._alert_hint.configure(text="预览已发送。如未看到横幅，请检查 Windows 通知和勿扰设置。",
                                       style="DormHint.TLabel")
        else:
            self._alert_hint.configure(text="无法发送通知，请稍后重试。", style="DormError.TLabel")

    def _set_reading_label(self):
        self._reading_label.set(f"剩余电量  ·  {self._saved.building} {self._saved.room}"
                                if self._saved.room else "剩余电量")

    def _toggle_catalog(self):
        if self._catalog:
            self._cancel()
            return
        student = self._fields["student_id"].get().strip()
        try:
            validate_student(student)
        except ValueError as exc:
            self._tabs.select(self._login_tab)
            self._login_hint.configure(text=str(exc))
            self._student.focus_set()
            return
        self._tabs.select(self._dorm_tab)
        self._catalog = self._loading = True
        self._update_dorm()
        self._edited()
        self._load_catalog(student)

    def _update_dorm(self):
        self._student.configure(state="readonly" if self._catalog else "normal")
        for key in DORM_FIELDS:
            choices = self._choices.get(key, ())
            enabled = choices and not self._loading
            self._boxes[key].configure(values=choices, state="readonly" if enabled else "disabled")
        self._catalog_button.configure(text="取消选择" if self._catalog else "从学校加载")
        if not self._catalog:
            hint = "如需换寝室，重新加载学校选项。" if self._saved.room else "学号在“自动登录”页填写，无需启用自动登录。"
        elif self._loading:
            hint = "正在读取学校选项，请稍候…"
        elif self._fields["room"].get():
            hint = "核对寝室后点“保存设置”。"
        else:
            hint = "按顺序选择寝室。选房期间不会查询电量。"
        self._hint.set(hint)

    def show_options(self, path, options):
        """Apply only the answer for the current parent chain."""
        if not self._catalog or not self._loading or len(path) >= len(DORM_FIELDS):
            return False
        if tuple(self._fields[k].get() for k in DORM_FIELDS[:len(path)]) != path:
            return False
        if not path:
            # Keep the last saved selection visible until the first page loads.
            for key in DORM_FIELDS:
                self._fields[key].set("")
        key = DORM_FIELDS[len(path)]
        self._choices[key] = options
        self._loading = False
        self._update_dorm()
        self._edited()
        self._boxes[key].focus_set()
        return True

    def end_catalog(self, *, restore=True):
        self._catalog = self._loading = False
        self._choices.clear()
        if restore:
            for key in DORM_FIELDS:
                self._fields[key].set(getattr(self._saved, key))
        self._update_dorm()
        self._edited()

    def _select(self, key):
        if not self._catalog or self._loading or self._fields[key].get() not in self._choices.get(key, ()):
            return
        length = DORM_FIELDS.index(key) + 1
        for child in DORM_FIELDS[length:]:
            self._fields[child].set("")
            self._choices.pop(child, None)
        self._loading = length < len(DORM_FIELDS)
        self._update_dorm()
        self._edited()
        if self._loading:
            self._request_options(tuple(self._fields[k].get() for k in DORM_FIELDS[:length]))

    def _draft(self) -> Config:
        fields = {key: value.get().strip() for key, value in self._fields.items()}
        mode = self._mode.get()
        return Config(**fields, monitor_id=self._monitor_choices[self._monitor.current()][0],
                      autostart=self._autostart.get(), keep_edge_open=mode == "keep",
                      background_query=mode == "background", independent_webview=mode == "webview",
                      alert_enabled=self._alert_enabled.get(), alert_threshold=self._alert_threshold.get().strip())

    def _mode_changed(self):
        mode = self._mode.get()
        self._mode_hint.set(MODE_HINTS[mode])
        if mode == "webview":
            self._extension_setup.grid_remove()
            if self._install_guide is not None and self._install_guide.winfo_exists():
                self._install_guide.destroy()
        else:
            self._extension_setup.grid()
        if mode == "background":
            self._background_settings.grid()
        else:
            self._background_settings.grid_remove()
        self._edited()

    def _edited(self):
        draft = self._draft()
        self._update_login(draft)
        dirty = draft != self._saved
        self._notice.set("有未保存的更改" if dirty else "")
        changing_browser = draft.independent_webview != self._saved.independent_webview and not (self._busy or self._catalog)
        if self._login_enabled and draft.student_id != self._saved.student_id and not (self._busy or self._loading):
            self._message.set("保存新学号时会删除原学号的自动登录密码。")
        elif changing_browser and self._login_enabled and not draft.independent_webview:
            self._message.set("切换到普通 Edge 后，自动登录将暂停，密码仍保留在本机。")
        elif changing_browser:
            self._message.set("保存设置后，将使用所选模式查询。")
        else:
            default = "等待自动查询" if self._saved.room else "在“自动登录”页填写学号，选择寝室后保存。"
            self._message.set(self._current_message or default)
        self._status.configure(style="DormError.TLabel" if self._current_error and not changing_browser else "DormHint.TLabel")
        try:
            parse_threshold(draft.alert_threshold)
            valid_threshold = True
        except ValueError:
            valid_threshold = False
        preview = valid_threshold and draft.alert_enabled and self._preview is not None
        self._preview_button.state(["!disabled"] if preview else ["disabled"])
        ready = valid_threshold and draft.room and not self._loading and (dirty or self._catalog)
        self._save_button.state(["!disabled"] if ready else ["disabled"])
        self._refresh.state(["disabled"] if self._catalog or (not self._busy and (dirty or not self._saved.room)) else ["!disabled"])
        self._catalog_button.state(["disabled"] if self._busy or not self._load_catalog else ["!disabled"])
        self._choose_room.state(["disabled"] if self._busy or self._catalog or not self._load_catalog else ["!disabled"])

    def _submit(self):
        draft = self._draft()
        if self._catalog and (self._loading or any(
                getattr(draft, k) not in self._choices.get(k, ()) for k in DORM_FIELDS)):
            return
        try:
            draft.validate()
            self._save(draft)
        except (OSError, ValueError, RuntimeError, DatabaseError) as exc:
            messagebox.showerror("无法保存设置", str(exc), parent=self.root)
            return
        self._saved = draft
        self._set_reading_label()
        self.end_catalog(restore=False)
        self._notice.set("设置已保存")

    def set_status(self, value=None, updated_at="", message="", busy=False, error=False, low_power=False):
        self._busy = busy
        self._current_message = message
        self._current_error = error
        self._reading.set("—" if value is None else str(value))
        self._warning.set("电量偏低" if low_power else "")
        self._time.set(f"上次更新  {updated_at}" if updated_at else "等待首次查询")
        self._refresh.configure(text="取消查询" if busy else "立即查询")
        self._edited()

    def show_installation_guide(self, extension, extensions_url) -> bool:
        if self._mode.get() == "webview":
            return False
        if self._install_guide is not None and self._install_guide.winfo_exists():
            self._install_guide.deiconify()
            self._install_guide.lift()
            return False
        guide = self._install_guide = tk.Toplevel(self.root)
        guide.title("安装 Edge 扩展")
        guide.transient(self.root)
        guide.resizable(False, False)
        panel = ttk.Frame(guide, padding=16)
        panel.pack(fill="both", expand=True)
        status = tk.StringVar(guide)

        def copy(text, caption):
            try:
                guide.clipboard_clear()
                guide.clipboard_append(text)
                status.set(f"{caption}已复制")
            except tk.TclError:
                status.set("剪贴板正忙，可在输入框中选中文本后按 Ctrl+C。")

        def copy_row(row, text, caption):
            field = ttk.Entry(panel, width=46)
            field.insert(0, text)
            field.configure(state="readonly")
            field.grid(row=row, column=0, sticky="ew", pady=(4, 8))
            ttk.Button(panel, text=f"复制{caption}", command=lambda: copy(text, caption)).grid(
                row=row, column=1, padx=(8, 0), pady=(4, 8))

        def instruction(row, text):
            ttk.Label(panel, text=text, wraplength=450, justify="left").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(3, 0))

        def open_folder():
            try:
                os.startfile(extension)
            except OSError as exc:
                status.set(f"无法打开文件夹：{exc.strerror or exc}")

        instruction(0, "1. 在用于校园登录的 Edge 个人资料中打开扩展管理页。若页面空白，请点“复制地址”，在地址栏中粘贴并回车。")
        copy_row(1, extensions_url, "地址")
        instruction(2, "2. 打开“开发人员模式”，点击“加载解压缩的扩展”。")
        instruction(3, "3. 点“复制目录”，在 Edge 弹出的文件夹选择框中按 Ctrl+L，粘贴并回车，再点“选择文件夹”确认整个扩展文件夹。")
        copy_row(4, str(extension), "目录")
        instruction(5, "4. 看到“华东师大宿舍电量”后，回到桌面程序保存寝室设置，点击“立即查询”。")
        ttk.Separator(panel).grid(row=6, column=0, columnspan=2, sticky="ew", pady=(12, 8))
        actions = ttk.Frame(panel)
        actions.grid(row=7, column=0, columnspan=2, sticky="ew")
        actions.columnconfigure(0, weight=1)
        ttk.Label(actions, textvariable=status, style="DormHint.TLabel", wraplength=220).grid(
            row=0, column=0, sticky="w")
        ttk.Button(actions, text="查看文件夹", command=open_folder).grid(row=0, column=1, padx=(0, 6))
        ttk.Button(actions, text="关闭", command=guide.destroy).grid(row=0, column=2)
        guide.update_idletasks()
        return True

    def show(self):
        self.root.deiconify()
        self.root.lift()
        if not self._fields["student_id"].get().strip():
            self._tabs.select(self._login_tab)
            self._student.focus_set()
