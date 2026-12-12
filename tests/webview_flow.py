"""Run the real Windows host, Python session and portal scripts on an offline fixture.

Build webview_host/build.ps1 first. The test uses cryptography for a disposable
TLS identity. Only the test host gets the loopback routes and certificate pin.
"""

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
from dorm_electricity import credentials
from dorm_electricity.auto_login import SavedLogin
from dorm_electricity.config import Config, app_dir
from dorm_electricity.webview_session import WebViewSession
from webview_host.test_host import DELAY_NOTICE, certificate


HOSTS = ("epay.ecnu.edu.cn", "sso.ecnu.edu.cn")
LOGIN = "/login?service=https%3A%2F%2Fepay.ecnu.edu.cn%2Fepaycas%2Fj_spring_cas_security_check"
STEPS = ["utilities", "electricity", "confirmed", "area=普陀校外公寓", "building=同普路1号楼",
         "floor=4", "room=1403", "query"]


@contextmanager
def local_school(directory):
    fixture = (TESTS / "portal_fixture.html").read_text(encoding="utf-8").replace("MOCK_LAYOUT", "bootstrap")
    fixture = fixture.replace("请核对房间信息", DELAY_NOTICE)
    fixture = fixture.replace('console.log("fixture:" + event)', """{
        const steps = (window.fixtureSteps ||= []);
        steps.push(event);
        if (event === 'query' || event === 'PAYMENT_CLICKED') {
            fetch('/fixture-trace', {method:'POST', body:JSON.stringify(steps)});
        }
    }""")
    state = {"balance": "17.20", "expired": False, "cookie_seen": [], "traces": [], "sso": 0,
             "login": "/login", "submits": 0, "challenge": False, "reject": False}
    login_fixture = (TESTS / "campus_login_fixture.html").read_text(encoding="utf-8")
    cookie = secrets.token_hex(16)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            host = self.headers.get("Host")
            if host == HOSTS[0] and self.path == "/epaycas/":
                old = SimpleCookie(self.headers.get("Cookie", "")).get("test_session")
                state["cookie_seen"].append(bool(old and old.value == cookie))
                if state["expired"]:
                    self.send_response(302)
                    self.send_header("Location", "https://" + HOSTS[1] + state["login"])
                    self.end_headers()
                    return
                body = fixture.replace("MOCK_RESULT", state["balance"])
                self.send_response(200)
                self.send_header("Set-Cookie", f"test_session={cookie}; Path=/; Secure; HttpOnly; SameSite=Lax")
            elif host == HOSTS[1] and self.path == state["login"]:
                state["sso"] += 1
                body = login_fixture + """<script>
                    window.addEventListener("login-submit", () => location.replace("/simulated-submit"));
                    </script>"""
                if state["challenge"]:
                    body += '<input autocomplete="one-time-code">'
                self.send_response(200)
            elif host == HOSTS[1] and self.path == "/simulated-submit":
                state["submits"] += 1
                state["expired"] = state["reject"]
                self.send_response(302)
                self.send_header("Location", "https://" + HOSTS[0] + "/epaycas/")
                self.end_headers()
                return
            else:
                self.send_error(404)
                return
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def do_POST(self):
            if self.headers.get("Host") != HOSTS[0] or self.path != "/fixture-trace":
                self.send_error(404)
                return
            state["traces"].append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    pem, pin = certificate(directory)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(pem)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            mappings = ",".join(f"MAP {host} 127.0.0.1:{server.server_port}" for host in HOSTS) + ",MAP * ~NOTFOUND"
            yield state, mappings, pin
        finally:
            server.shutdown()
            thread.join()


def verify_routes(host_pid, mappings, pin):
    # On startup the host is idle until WebViewSession consumes its ready event.
    # Refuse to send the navigation command if an administrator override, a
    # quoting error or a different runtime discarded any of our isolation flags.
    cmd = r"""
    $browser = @(Get-CimInstance Win32_Process -Filter "Name='msedgewebview2.exe' AND ParentProcessId=$env:FIXTURE_PID")
    foreach ($process in $browser) {
        $argsText = $process.CommandLine.Replace('"', '')
        if ($argsText.Contains("--host-resolver-rules=$env:FIXTURE_ROUTES") -and
            $argsText.Contains("--ignore-certificate-errors-spki-list=$env:FIXTURE_PIN") -and
            $argsText.Contains('--no-proxy-server')) { exit 0 }
    }
    exit 1
    """
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd], check=True, timeout=15,
                   env=dict(os.environ, FIXTURE_PID=str(host_pid), FIXTURE_ROUTES=mappings, FIXTURE_PIN=pin),
                   creationflags=subprocess.CREATE_NO_WINDOW)


def visible_window(pid):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = (callback, wintypes.LPARAM)
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    visible = False

    @callback
    def check(hwnd, unused):
        nonlocal visible
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            visible = True
            return False
        return True

    user32.EnumWindows(check, 0)
    return visible


def finish_query(session, pid, interactive):
    deadline = time.monotonic() + 25
    was_visible = False
    while time.monotonic() < deadline:
        was_visible |= visible_window(pid)
        if not interactive:
            assert not was_visible, "Unattended query displayed a host window."
        outcome = session.poll()
        if outcome:
            if interactive:
                assert was_visible, "No visible window for interactive query."
            session.idle()
            break
        time.sleep(0.05)
    else:
        raise TimeoutError("Timed out waiting for offline portal flow.")
    deadline = time.monotonic() + 5
    while visible_window(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not visible_window(pid), "The idle host window should be hidden."
    return outcome


def check_catalog(session, pid):
    path = ()
    for choices, selection in [
        (("剑川路公寓", "普陀校外公寓"), "普陀校外公寓"),
        (("同普路2号楼", "同普路1号楼"), "同普路1号楼"),
        (("3", "4"), "4"),
        (("1401", "1402", "1403"), None),
    ]:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            assert not visible_window(pid), "Listing should stay hidden on the portal."
            outcome = session.poll()
            if outcome:
                assert outcome == ("options", (path, choices)), outcome
                break
            time.sleep(0.05)
        else:
            raise TimeoutError(f"No options received for {path!r}")
        if selection is not None:
            path += (selection,)
            session.request_options(path)
    session.idle()


def check_auto_login(session, config, pid, school):
    # This account was generated just for this isolated host. No real
    # credentials, navigation to the network or password logging.
    assert not credentials.has_login(config.student_id)
    login = SavedLogin(config.student_id)

    def background(expected):
        session.begin(secrets.token_hex(16), config, False, authorize_login=login.authorize)
        outcome = finish_query(session, pid, False)
        assert outcome[0] == expected, outcome

    try:
        login.save("fixture-密'\"\\💡")
        school["login"] = LOGIN + "&extra=other"
        background("login_required")
        assert not login.pending and not school["submits"]
        school.update(login=LOGIN, challenge=True)
        background("login_required")
        assert not login.pending and not school["submits"]
        school.update(challenge=False)
        background("done")
        assert login.pending and school["submits"] == 1 and school["traces"][-1] == STEPS
        login.finish(True)
        background("done")
        assert not login.pending and school["submits"] == 1
        school.update(expired=True, reject=True)
        background("login_required")
        assert login.pending and school["submits"] == 2
        assert SavedLogin(config.student_id).blocked  # including after a crash
        login.finish(False)
        assert not login.authorize()
    finally:
        credentials.delete_login(config.student_id)


def run(directory):
    with local_school(directory) as (school, routes, pin):
        args = (f'--host-resolver-rules="{routes}" --ignore-certificate-errors-spki-list={pin} '
                '--disable-background-networking --disable-quic --no-proxy-server')
        with patch.dict(os.environ, LOCALAPPDATA=str(directory), WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=args):
            os.environ.pop("WEBVIEW2_USER_DATA_FOLDER", None)
            session = WebViewSession()
            config = Config("test-" + secrets.token_hex(16), "普陀校外公寓", "同普路1号楼", "4", "1403",
                            independent_webview=True)
            try:
                session.begin_catalog(secrets.token_hex(16), config.student_id)
                host = session.host
                pid = host.process.pid
                ready = host.events.get(timeout=25)
                assert ready["event"] == "ready", ready
                assert session.profile.is_relative_to(app_dir() / "WebView2Profile")
                verify_routes(pid, routes, pin)
                assert not visible_window(pid)
                host.events.put(ready)
                check_catalog(session, pid)
                assert not school["traces"], school["traces"]
                session.begin(secrets.token_hex(16), config, True)
                assert session.host is host
                assert finish_query(session, pid, True) == ("done", "17.20")

                school["balance"] = "0"
                session.begin(secrets.token_hex(16), config, False)
                assert session.host is host and host.process.poll() is None
                assert finish_query(session, pid, False) == ("done", "0")

                school["expired"] = True
                session.begin(secrets.token_hex(16), config, False)
                assert session.host is host and host.process.poll() is None
                result = finish_query(session, pid, False)
                assert result[0] == "login_required", result
                assert school["sso"] == 1, school["sso"]
                assert school["cookie_seen"] == [False, True, True, True], school["cookie_seen"]
                assert school["traces"] == [STEPS, STEPS], school["traces"]
                check_auto_login(session, config, pid, school)
            finally:
                session.close()
    print("PASS: four live dropdowns without submitting, real WebView2 interactive result, hidden repeat with zero balance and same session cookie,"
          " exact room selection, hidden login expiry, trusted password login, challenges and retry lock.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="dorm-webview-test-") as directory:
        try:
            run(Path(directory))
        finally:
            # Give the runtime's child processes time to release their temporary profile.
            time.sleep(1)
