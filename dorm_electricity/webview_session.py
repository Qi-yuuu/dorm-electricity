"""Drive one private WebView2 controller for the active campus account."""

import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from .config import app_dir
from .store import valid_reading

SSO = "https://sso.ecnu.edu.cn"
EPAY = "https://epay.ecnu.edu.cn"
NEXT_PHASE = {"entry": "type", "type": "form", "form": "read"}
LOGIN_REQUIRED = "校园平台需要重新登录。请点“立即查询”，在内置窗口登录学校账号。"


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

    def begin(self, token, config, interactive):
        fields = config.query_fields()
        account = hashlib.sha256(fields["student_id"].encode()).hexdigest()
        profile = app_dir() / "WebView2Profile" / account
        if self.host is None or self.profile != profile or self.host.process.poll() is not None:
            self.close()
            self.host = Host(profile)
            self.profile = profile
        self.fields = fields
        self.interactive = interactive
        self.token = token
        self.document = self.origin = None
        self.phase = "entry"
        if self.host.ready:
            self._start_navigation()

    def _start_navigation(self):
        self.host.commands.put({"op": "start", "token": self.token, "interactive": self.interactive})

    def idle(self):
        if self.token and self.host:
            self.host.commands.put({"op": "idle", "token": self.token})
        self.token = None

    def progress(self):
        if self.origin == SSO:
            return "请在内置窗口选择扫码、账号密码或通行密钥登录。" if self.interactive else "正在检查校园登录状态…"
        return {"entry": "正在打开水电缴费…", "type": "正在选择用电缴费…",
                "form": "正在选择寝室…", "read": "正在读取剩余电量…"}[self.phase]

    def close(self):
        if self.host:
            self.host.close()
        self.host = self.profile = self.token = None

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
        if kind == "document":
            if self.document == document:
                return
            from .webview_portal import make_script
            self.document, self.origin = document, origin
            self.last_request = 0
            if origin == SSO and self.interactive:
                # Account entry, QR login and passkeys belong to the school's page.
                return
            script = make_script(token=self.token, document=document, config=self.fields, phase=self.phase,
                                 login_clicked=False, interactive=self.interactive)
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
            self.host.commands.put({"op": "reply", "token": self.token, "document": document,
                                    "request": request, "ok": ok})
            return outcome

    def _action(self, origin, data):
        action = data.get("type")
        if action == "phase" and origin == EPAY and self.phase in NEXT_PHASE and data.get("phase") == NEXT_PHASE[self.phase]:
            self.phase = data["phase"]
        elif action == "result" and origin == EPAY and self.phase == "read" and valid_reading(data.get("value")):
            return True, ("done", data["value"])
        elif action == "login_required" and origin == SSO and not self.interactive:
            return True, ("login_required", LOGIN_REQUIRED)
        elif action == "error" and isinstance(data.get("message"), str):
            return True, ("error", data["message"][:240] or "内置浏览器未完成查询。")
        else:
            return False, None
        return True, None
