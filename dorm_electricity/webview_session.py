"""Drive one private WebView2 controller for the active campus account."""

import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from .config import app_dir, valid_dorm_label
from .store import valid_reading

SSO = "https://sso.ecnu.edu.cn"
EPAY = "https://epay.ecnu.edu.cn"
NEXT_PHASE = {"entry": "type", "type": "form", "form": "read"}
LOGIN_REQUIRED = "校园平台需要重新登录。请点“立即查询”，在内置窗口登录学校账号。"


def _profile(student_id):
    return app_dir() / "WebView2Profile" / hashlib.sha256(student_id.encode()).hexdigest()


class Host:
    def __init__(self, profile):
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1] / "build"))
        executable = root / "webview-host" / "DormWebViewHost.exe"
        if not executable.is_file():
            raise FileNotFoundError("找不到 WebView2 宿主，请使用完整的新版 EXE，或按安装指南从源码构建。")
        profile.mkdir(parents=True, exist_ok=True)
        self.process = subprocess.Popen(
            [str(executable), "--profile", str(profile)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
            env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
        )
        self.events = queue.Queue()
        self.commands = queue.Queue()
        self.ready = False
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.writer = threading.Thread(target=self._write, daemon=True)
        self.reader.start()
        self.writer.start()

    def _read(self):
        try:
            with self.process.stdout as stream:
                for line in stream:
                    event = json.loads(line.decode("utf-8-sig"))
                    if isinstance(event, dict):
                        self.events.put(event)
        except (OSError, UnicodeError, ValueError):
            pass
        finally:
            self.events.put({"event": "disconnected"})

    def _write(self):
        try:
            with self.process.stdin as stream:
                while (cmd := self.commands.get()) is not None:
                    stream.write(json.dumps(cmd, ensure_ascii=False).encode("utf-8") + b"\n")
                    stream.flush()
        except (OSError, ValueError):
            self.events.put({"event": "disconnected"})

    def close(self):
        self.commands.put({"op": "quit"})
        self.commands.put(None)
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


class WebViewSession:
    def __init__(self):
        self.host = None
        self.profile = None
        self.token = None
        self.origin = None
        self.catalog = False
        self._clear_options()

    def _clear_options(self):
        self._pending_request = None
        self._expected_path = ()
        self._choices = {}

    def uses_account(self, student_id):
        return self.host is not None and self.profile == _profile(student_id) and self.host.process.poll() is None

    def begin(self, token, config, interactive, *, authorize_login=None):
        fields = config.query_fields()
        self._begin(token, fields["student_id"], interactive, fields,
                    None if interactive or not config.independent_webview else authorize_login)

    def begin_catalog(self, token, student_id):
        """Use the account's profile for login but pass no identifying fields into the page."""
        self._begin(token, student_id, True, None)

    def _begin(self, token, student_id, interactive, fields, authorize_login=None):
        if not self.uses_account(student_id):
            self.close()
            profile = _profile(student_id)
            self.host = Host(profile)
            self.profile = profile
        self._clear_options()
        self.catalog = fields is None
        self.fields = fields or {}
        self.interactive = interactive
        self._authorize_login = authorize_login
        self._signing_in = False
        self.token = token
        self.document = self.origin = None
        self.phase = "entry"
        if self.host.ready:
            self._start_navigation()

    def _start_navigation(self):
        cmd = {"op": "start", "token": self.token, "interactive": self.interactive}
        if self.catalog:
            cmd["catalog"] = True
        elif self._authorize_login is not None:
            cmd["autoLogin"] = True
        self.host.commands.put(cmd)

    def request_options(self, path):
        """Resume the page's suspended options request with the user's next parent path."""
        if not self.token or not self.catalog or self._pending_request is None:
            raise ValueError("当前没有可继续的寝室选择，请重新加载。")
        path = tuple(path)
        if not 1 <= len(path) <= 3 or any(
                label not in self._choices.get(path[:i], ()) for i, label in enumerate(path)):
            raise ValueError("请从学校已提供的选项中逐级选择寝室。")
        self._expected_path = path
        self.host.commands.put({"op": "reply", "token": self.token, "document": self.document,
                                "request": self._pending_request, "ok": True, "path": list(path)})
        self._pending_request = None

    def idle(self):
        if self.token and self.host:
            self.host.commands.put({"op": "idle", "token": self.token})
        self.token = None
        self._authorize_login = None
        self._clear_options()

    def progress(self):
        if self.origin == SSO:
            if self._signing_in:
                return "正在后台登录学校账号…"
            return "请在内置窗口选择扫码、账号密码或通行密钥登录。" if self.interactive else "正在检查校园登录状态…"
        if self.catalog and self.phase == "form":
            return "正在读取学校的寝室选项…"
        return {"entry": "正在打开水电缴费…", "type": "正在选择用电缴费…",
                "form": "正在选择寝室…", "read": "正在读取剩余电量…"}[self.phase]

    def close(self):
        if self.host:
            self.host.close()
        self.host = self.profile = self.token = None
        self._authorize_login = None
        self._clear_options()

    def poll(self):
        while self.host and self.token:
            try:
                event = self.host.events.get_nowait()
            except queue.Empty:
                return None
            outcome = self._handle(event)
            if outcome:
                return outcome
        return None

    def _handle(self, event):
        kind = event.get("event")
        if kind == "ready":
            if not self.host.ready:
                self.host.ready = True
                self._start_navigation()
            return
        if kind == "disconnected":
            self.close()
            return "error", "内置浏览器已退出。请确认已安装 Microsoft Edge WebView2 运行时，再点“立即查询”。"
        if kind == "error" and not event.get("token") and not self.host.ready:
            self.close()
            return "error", "内置浏览器启动失败。请检查 WebView2 运行时和本机资料目录后重试。"
        if event.get("token") != self.token:
            return
        if kind == "closed":
            return "cancelled", "已关闭内置查询窗口，保留上次读数。"
        if kind == "error":
            return "error", str(event.get("message") or "内置浏览器无法打开校园页面。")[:240]
        if kind == "login_required":
            return "login_required", LOGIN_REQUIRED
        origin, document = event.get("origin"), event.get("document")
        if origin not in (SSO, EPAY) or not isinstance(document, str) or not document:
            return
        if kind == "login_ready":
            # Only a native top-level event can authorize a single attempt.
            # A page's own messages arrive through the separate 'message' case.
            if origin != SSO or self.interactive or self.catalog or self._authorize_login is None:
                return
            authorize, self._authorize_login = self._authorize_login, None
            if not authorize():
                return "login_required", "无法安全开始自动登录，请点“立即查询”手动验证。"
            self._signing_in = True
            self.document, self.origin = document, origin
            self.host.commands.put({"op": "login", "token": self.token, "document": document})
        elif kind == "document":
            if self.document == document:
                return
            if self.catalog and self._choices:
                self._clear_options()
                return "error", "选择寝室期间学校页面已切换，请重新加载。"
            from .webview_portal import make_script
            self.document, self.origin = document, origin
            self.last_request = 0
            if origin == SSO and self.interactive:
                # Account entry, QR login and passkeys belong to the school's page.
                return
            script = make_script(token=self.token, document=document, config=self.fields, phase=self.phase,
                                 login_clicked=False, interactive=self.interactive, catalog=self.catalog)
            self.host.commands.put({"op": "eval", "token": self.token, "document": document, "script": script})
        elif kind == "message" and self.document == document and self.origin == origin:
            data = event.get("data")
            if not isinstance(data, dict) or data.get("token") != self.token or data.get("document") != document:
                return
            request = data.get("request")
            if type(request) is not int or request <= self.last_request:
                return
            self.last_request = request
            ok, outcome = self._action(origin, data)
            if ok is not None:
                self.host.commands.put({"op": "reply", "token": self.token, "document": document,
                                        "request": request, "ok": ok})
            return outcome

    def _action(self, origin, data):
        action = data.get("type")
        if action == "phase" and origin == EPAY and self.phase in NEXT_PHASE and data.get("phase") == NEXT_PHASE[self.phase]:
            if self.catalog and data["phase"] == "read":
                return False, None
            self.phase = data["phase"]
        elif (action == "options" and self.catalog and self.interactive and origin == EPAY
              and self.phase == "form" and self._pending_request is None):
            path, options = data.get("path"), data.get("options")
            if (not isinstance(path, list) or tuple(path) != self._expected_path
                    or not isinstance(options, list) or not 1 <= len(options) <= 256
                    or not all(valid_dorm_label(item) for item in options) or len(set(options)) != len(options)):
                return False, ("error", "学校返回的寝室选项无效，请重新加载。")
            self._choices[self._expected_path] = tuple(options)
            self._pending_request = data["request"]
            return None, ("options", (self._expected_path, tuple(options)))
        elif (action == "result" and not self.catalog and origin == EPAY and self.phase == "read"
              and valid_reading(data.get("value"))):
            return True, ("done", data["value"])
        elif action == "login_required" and origin == SSO and not self.interactive:
            return True, ("login_required", LOGIN_REQUIRED)
        elif action == "error" and isinstance(data.get("message"), str):
            return True, ("error", data["message"][:240] or "内置浏览器未完成查询。")
        else:
            return False, None
        return True, None
