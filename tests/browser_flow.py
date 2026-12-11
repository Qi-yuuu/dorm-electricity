"""Run offline against the installed Microsoft Edge, with playwright and cryptography.

    python tests/browser_flow.py

Only a temporary profile and synthetic portal responses are used.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import shutil
import tempfile
import time
import ssl
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from playwright.sync_api import sync_playwright


TESTS = Path(__file__).resolve().parent
EXTENSION = TESTS.parent / "extension"
STEPS = [
    "utilities", "electricity", "confirmed", "area=普陀校外公寓", "building=同普路1号楼",
    "floor=4", "room=1403", "query",
]

# The worker copy uses a stand-in for the desktop app. The extension's startup,
# tab management, content scripts and DOM events all run in Microsoft Edge.
NATIVE_STUB = """
chrome.runtime.sendNativeMessage = async (_host, msg, callback) => {
  if (msg.browser !== "edge") throw new Error("Missing Edge identity on native message");
  const {demoJob, demoResults = {}} = await chrome.storage.local.get(["demoJob", "demoResults"]);
  let reply = {ok: true};
  if (msg.type === "active") {
    reply.active = demoJob?.token === msg.token;
    if (reply.active && demoJob.loginMode === "handshake") {
      const {job} = await chrome.storage.session.get("job");
      await chrome.scripting.executeScript({
        target: {tabId: job.active}, world: "MAIN",
        func: () => window.replaceDuringHandshake?.()
      });
    }
  }
  if (msg.type === "poll") {
    reply.token = demoJob && demoJob.interactive === false ? demoJob.token : null;
    reply.background_query = demoJob?.backgroundQuery === true;
  }
  if (msg.type === "claim") {
    reply = demoJob?.token === msg.token
      ? {ok: true, browser: msg.browser, interactive: demoJob.interactive !== false,
         keep_edge_open: demoJob.keepOpen, background_query: demoJob.backgroundQuery === true,
         config: demoJob.config}
      : {ok: false};
    if (demoJob?.backgroundQuery) {
      const wins = await chrome.windows.getAll({windowTypes: ["normal"], populate: true});
      const reserved = chrome.runtime.getURL("query.html?pending");
      for (const win of wins) {
        const tab = win.tabs.find(t => [t.url, t.pendingUrl].some(url => url?.split("#", 1)[0] === reserved));
        if (tab) await chrome.storage.local.set({demoReservation: {
          window: win.id, focused: win.focused, state: win.state, active: tab.active, tabs: win.tabs.length
        }});
      }
    }
  }
  if (msg.type === "error" || msg.type === "result") {
    (demoResults[msg.token] ||= []).push(msg);
    await chrome.storage.local.set({demoResults});
  }
  if (callback) callback(reply);
  return reply;
};
"""


@contextmanager
def sso_server(directory):
    # DNR response-header rules see real HTTP responses. A response synthesized
    # by DevTools Fetch.fulfillRequest would bypass this stage in Edge.
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sso.ecnu.edu.cn")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("sso.ecnu.edu.cn"),
                                                       x509.DNSName("epay.ecnu.edu.cn")]), critical=False)
            .sign(key, hashes.SHA256()))
    pem = directory / "local-sso.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) +
                    key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path in ("/ticket", "/valid-session"):
                self.send_response(302)
                target = ("https://epay.ecnu.edu.cn/after-sso" if self.path == "/valid-session"
                          else "https://sso.ecnu.edu.cn/login")
                self.send_header("Location", target)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if self.path == "/after-sso":
                fixture = (TESTS / "portal_fixture.html").read_text(encoding="utf-8")
                self.wfile.write(fixture.replace("MOCK_LAYOUT", "nested").replace("MOCK_RESULT", "19.85").encode())
                return
            self.wfile.write(b"<script>window.loginScriptRan=true;"
                             b"console.log('fixture:login-page-executed'+location.search);</script>")

        def log_message(self, *args):
            pass

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(pem)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def unavailable_window(worker):
    """Exercise missing/closing windows and rejected claims before the desktop fallback."""
    result = worker.evaluate("""async staleToken => {
      const original = {getAll: chrome.windows.getAll, create: chrome.tabs.create, send: chrome.runtime.sendNativeMessage};
      const tabIds = async () => (await chrome.tabs.query({})).map(t => t.id).sort();
      const initialTabs = await tabIds();
      let claims = 0;
      let polls = 0;
      chrome.runtime.sendNativeMessage = (...args) => {
        if (args[1].type === "claim") claims++;
        if (args[1].type === "poll") polls++;
        return original.send(...args);
      };
      try {
        chrome.windows.getAll = async () => [];
        onAlarm({name: POLL});
        await serial(() => {});
        chrome.windows.getAll = original.getAll;
        chrome.tabs.create = async () => { throw new Error("Window closed while creating tab"); };
        onAlarm({name: POLL});
        await serial(() => {});
        const claimsBeforeFallback = claims;
        chrome.tabs.create = original.create;
        await serial(() => begin(staleToken));
        await serial(() => begin(staleToken, initialTabs[0]));
        return {polls, claimsBeforeFallback, claims, initialTabs, finalTabs: await tabIds()};
      } finally {
        chrome.windows.getAll = original.getAll;
        chrome.tabs.create = original.create;
        chrome.runtime.sendNativeMessage = original.send;
      }
    }""", secrets.token_hex(16))
    assert result["polls"] == 2 and result["claimsBeforeFallback"] == 0, result
    assert result["claims"] == 2 and result["finalTabs"] == result["initialTabs"], result


def scenario(context, worker, extension_id, reading, *, layout="nested", expired=False, silent_sso=False,
             login_mode=None, desktop_fallback=False, keep_open=None, alone=False, background=False):
    token = secrets.token_hex(16)
    fixture = (TESTS / "portal_fixture.html").read_text(encoding="utf-8")
    fixture = fixture.replace("MOCK_LAYOUT", layout).replace("MOCK_RESULT", reading)
    trace = []
    sso_trace = []
    pending_entry = []
    def record(entry):
        if entry.text.startswith("fixture:"):
            trace.append(entry.text.removeprefix("fixture:"))
        if entry.text.startswith("sso-fixture:"):
            sso_trace.append(entry.text.removeprefix("sso-fixture:"))

    def intercept(route):
        if route.request.url == "https://epay.ecnu.edu.cn/epaycas/":
            if expired:
                # Hold the background tab while an independent user tab visits SSO.
                pending_entry.append(route)
            elif login_mode:
                route.fulfill(content_type="text/html", body=(
                    f"<script>location.replace('https://sso.ecnu.edu.cn/login?mode={login_mode}')</script>"))
            elif silent_sso:
                route.fulfill(content_type="text/html", body=(
                    "<script>location.replace('https://sso.ecnu.edu.cn/valid-session')</script>"))
            else:
                route.fulfill(content_type="text/html; charset=utf-8", body=fixture)
        elif login_mode and route.request.url == f"https://sso.ecnu.edu.cn/login?mode={login_mode}":
            route.fulfill(content_type="text/html; charset=utf-8", path=TESTS / "sso_fixture.html")
        elif (silent_sso or login_mode) and route.request.url == "https://epay.ecnu.edu.cn/after-sso":
            route.fulfill(content_type="text/html; charset=utf-8", body=fixture)
        else:
            route.abort()

    context.on("console", record)
    scheduled = expired or silent_sso or desktop_fallback or background
    route_pattern = "https://epay.ecnu.edu.cn/**" if scheduled else "https://**/*"
    context.route(route_pattern, intercept)
    try:
        worker.evaluate("job => chrome.storage.local.set({demoJob: job})", {
            "token": token,
            "interactive": not scheduled,
            "loginMode": login_mode,
            "keepOpen": keep_open,
            "backgroundQuery": background,
            "config": {"student_id": "000000", "area": "普陀校外公寓", "building": "同普路1号楼",
                       "floor": "4", "room": "1403"},
        })
        if desktop_fallback:
            unavailable_window(worker)
        elif scheduled:
            worker.evaluate("() => chrome.alarms.create('quarter-hour', {when: Date.now() + 250})")
        if expired:
            deadline = time.monotonic() + 10
            while not pending_entry and time.monotonic() < deadline:
                worker.evaluate("1")
                time.sleep(0.05)
            assert pending_entry, "Scheduled query did not open its background tab."
            rules = worker.evaluate("() => chrome.declarativeNetRequest.getSessionRules()")
            assert len(rules) == 1 and len(rules[0]["condition"]["tabIds"]) == 1, rules
            manual = context.new_page()
            try:
                manual.goto("https://sso.ecnu.edu.cn/login?ordinary-tab")
                assert manual.evaluate("window.loginScriptRan === true")
                pending_entry[0].fulfill(content_type="text/html", body=(
                    "<script>location.replace('https://sso.ecnu.edu.cn/ticket')</script>"))
            finally:
                manual.close()
        elif desktop_fallback or not scheduled:
            page = context.new_page()
            if alone:
                for previous in context.pages:
                    if previous != page:
                        previous.close()
            page.goto(f"chrome-extension://{extension_id}/query.html#{token}", wait_until="commit")
            if login_mode == "manual":
                page.wait_for_url("https://sso.ecnu.edu.cn/login?mode=manual")
                page.wait_for_function("document.querySelector('#webauthnLoginForm input')?.value === '000000'")
                page.locator("#webauthSubmitBtn").click()
        deadline = time.monotonic() + (25 if login_mode else 100)
        result = None
        while not result and time.monotonic() < deadline:
            result = worker.evaluate("async t => (await chrome.storage.local.get('demoResults')).demoResults?.[t]", token)
            if not result:
                time.sleep(0.15)
        if not result:
            pages = [(p.url, p.locator("body").inner_text(timeout=1500)[:250]) for p in context.pages]
            job = worker.evaluate("() => chrome.storage.session.get('job')")
            raise AssertionError(f"No native reply. Trace {trace}, SSO {sso_trace}; test pages {pages}; test job {job}")
        assert len(result) == 1, result
        worker.evaluate("() => serial(() => {})")
        if login_mode:
            expected = ["init-reset", "preference-restored"]
            if login_mode == "handshake":
                expected.append("handshake-replacement")
            if login_mode == "manual":
                expected.append("user-click")
            expected.append("submit:live:000000")
            if login_mode != "toast":
                expected.append("confirmed")
            assert sso_trace == expected, (sso_trace, result)
        expected_steps = [] if login_mode == "toast" else STEPS
        if expired:
            expected_steps = ["login-page-executed?ordinary-tab"]
        assert trace == expected_steps, (trace, result)
        if scheduled:
            deadline = time.monotonic() + 5
            while worker.evaluate("() => chrome.declarativeNetRequest.getSessionRules()") and time.monotonic() < deadline:
                time.sleep(0.05)
            assert worker.evaluate("() => chrome.declarativeNetRequest.getSessionRules()") == []
        return result[0]
    finally:
        context.unroute(route_pattern, intercept)
        context.remove_listener("console", record)


def run(edge=None):
    with tempfile.TemporaryDirectory() as temp, sso_server(Path(temp)) as port, sync_playwright() as pw:
        path = Path(temp)
        ext = path / "extension"
        shutil.copytree(EXTENSION, ext)
        manifest = json.loads((ext / "manifest.json").read_text(encoding="utf-8"))
        script = ext / manifest["background"]["service_worker"]
        script.write_text(NATIVE_STUB + script.read_text(encoding="utf-8"), encoding="utf-8")
        context = pw.chromium.launch_persistent_context(
            str(path / "profile"), channel="msedge", executable_path=str(edge) if edge else None,
            headless=True, no_viewport=True, ignore_https_errors=True,
            args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}",
                  "--no-proxy-server",
                  f"--host-resolver-rules=MAP sso.ecnu.edu.cn 127.0.0.1:{port},"
                  f"MAP epay.ecnu.edu.cn 127.0.0.1:{port},MAP * ~NOTFOUND"],
        )
        try:
            worker = next(iter(context.service_workers), None) or context.wait_for_event("serviceworker")
            assert worker.evaluate("() => navigator.userAgent.includes(' Edg/')")
            print("PASS: extension started in Microsoft Edge.")
            extension_id = worker.url.split("/")[2]
            background_mode(context, worker, extension_id)
            print("PASS: optional permission grant/revoke, zero-window alarm, minimized query and tab cleanup.")
            waiting_window(context, worker, extension_id)
            cleanup_cases(worker)
            navigation_ownership(context, worker)
            print("PASS: last-window preference, cancellation, failed/rejected results and user navigation.")
            fallback = scenario(context, worker, extension_id, "5.12", desktop_fallback=True)
            assert (fallback["type"], fallback["value"]) == ("result", "5.12"), fallback
            print("PASS: failed background tab leaves job pending for desktop launcher; rejected claims leave no tabs.")
            for mode in ("initialization", "handshake", "manual", "toast"):
                result = scenario(context, worker, extension_id, "12.34", login_mode=mode)
                if mode == "toast":
                    assert result["type"] == "error" and "通行密钥验证未完成" in result["message"], result
                else:
                    assert (result["type"], result["value"]) == ("result", "12.34"), result
                print(f"PASS: SSO {mode}, exactly one submission from the live passkey form.")
            for layout in ("nested", "bootstrap"):
                result = scenario(context, worker, extension_id, "0", layout=layout)
                assert (result["type"], result["value"]) == ("result", "0"), result
                print(f"PASS: {layout} labels, cascade to 1403, query-only, fresh zero reading.")
            failed = scenario(context, worker, extension_id, "查询失败")
            assert failed["type"] == "error" and "value" not in failed, failed
            print("PASS: invalid electricity emitted only an error, preserving the previous reading.")
            expired = scenario(context, worker, extension_id, "", expired=True)
            assert expired.get("code") == "login_required" and expired["type"] == "error", expired
            print("PASS: scheduled SSO stopped before page scripts, independent SSO tab worked, rule cleared.")
            silent = scenario(context, worker, extension_id, "19.85", silent_sso=True)
            assert (silent["type"], silent["value"]) == ("result", "19.85"), silent
            print("PASS: valid CAS session redirected silently and completed the scheduled query.")
            for retry in (False, True):
                cancelled_query(context, worker, extension_id, retry)
            print("PASS: cancelled query abandoned before its next click, immediate replacement succeeds.")
            cancelled_query(context, worker, extension_id, False, background=True)
            print("PASS: cancellation in a temporary minimized window preserves a newly opened user tab.")
        finally:
            context.close()


def cancelled_query(context, worker, extension_id, retry, *, background=False):
    old_token = secrets.token_hex(16)
    worker.evaluate("job => chrome.storage.local.set({demoJob:job})", {
        "token": old_token, "interactive": not background, "backgroundQuery": background, "config": {},
    })
    url = "https://epay.ecnu.edu.cn/epaycas/"
    def hold(route):
        route.fulfill(content_type="text/html; charset=utf-8",
                      body="<button hidden id='later' onclick=\"console.log('old-click')\">水电缴费</button>")
    clicks = []
    def record(entry):
        if entry.text == "old-click":
            clicks.append(entry.text)
    context.on("console", record)
    context.route(url, hold)
    try:
        if background:
            for page in context.pages:
                page.close()
            with context.expect_page() as opened:
                worker.evaluate("() => chrome.alarms.create('quarter-hour', {when:Date.now() + 250})")
            old_page = opened.value
        else:
            old_page = context.new_page()
            old_page.goto(f"chrome-extension://{extension_id}/query.html#{old_token}", wait_until="commit")
        old_page.locator("#later").wait_for(state="attached")
        if background:
            user_page = context.new_page()
        worker.evaluate("() => chrome.storage.local.remove('demoJob')")
    finally:
        context.unroute(url, hold)
    try:
        if retry:
            result = scenario(context, worker, extension_id, "8.16")
            assert (result["type"], result["value"]) == ("result", "8.16")
        else:
            old_page.locator("#later").evaluate("button => { button.hidden = false; }")
        if not old_page.is_closed():
            old_page.wait_for_event("close", timeout=10000)
        old_results = worker.evaluate("async t => (await chrome.storage.local.get('demoResults')).demoResults?.[t]", old_token)
        assert not clicks and not old_results, (clicks, old_results)
        if background:
            assert context.pages == [user_page] and user_page.url == "about:blank"
    finally:
        context.remove_listener("console", record)


def background_mode(context, worker, extension_id):
    page = context.pages[0]
    permission_url = f"chrome-extension://{extension_id}/background.html"
    page.goto(permission_url)
    grant = page.get_by_role("button", name="允许后台运行")
    revoke = page.get_by_role("button", name="撤销后台权限")
    for _ in range(2):
        grant.click()
        revoke.wait_for()
        assert worker.evaluate("() => chrome.permissions.contains({permissions:['background']})")
        revoke.click()
        grant.wait_for()
        assert not worker.evaluate("() => chrome.permissions.contains({permissions:['background']})")
    page.close()
    windows = "() => chrome.windows.getAll({windowTypes:['normal']})"
    reservation = "async () => (await chrome.storage.local.get('demoReservation')).demoReservation"
    assert worker.evaluate(windows) == []
    assert worker.evaluate("() => createBackgroundTab(true)") is None
    assert worker.evaluate(windows) == []
    with context.expect_page() as reopened:
        worker.evaluate("url => chrome.windows.create({url})", permission_url)
    page = reopened.value
    page.get_by_role("button", name="允许后台运行").click()
    page.get_by_role("button", name="撤销后台权限").wait_for()
    page.close()
    assert worker.evaluate(windows) == []
    # Strip both tab IDs and the window ID from the create response. The
    # actual Edge window and tabs remain real, including their load timing.
    worker.evaluate("""() => {
      globalThis.originalWindowCreate = chrome.windows.create;
      chrome.windows.create = async props => { await originalWindowCreate(props); return {}; };
    }""")
    try:
        worker.evaluate("t => serial(() => begin(t, undefined, true))", secrets.token_hex(16))
        assert worker.evaluate(windows) == []
    finally:
        worker.evaluate("() => { chrome.windows.create = originalWindowCreate; delete globalThis.originalWindowCreate; }")
    result = scenario(context, worker, extension_id, "6.15", background=True, keep_open=True)
    assert (result["type"], result["value"]) == ("result", "6.15"), result
    first = worker.evaluate(reservation)
    assert first["state"] == "minimized" and not first["focused"] and first["tabs"] == 1, first
    assert not context.pages and worker.evaluate(windows) == []
    result = scenario(context, worker, extension_id, "", expired=True, background=True)
    assert result["code"] == "login_required" and worker.evaluate(windows) == [], result
    # A lost race must remove only the reserved tab, even in a newly created window.
    worker.evaluate("t => serial(() => begin(t, undefined, true))", secrets.token_hex(16))
    assert worker.evaluate(windows) == []
    # While the desktop is considering a claim the user can navigate the new
    # tab or open another tab. Rejection must never close the user's content.
    ordinary = worker.evaluate("""async token => {
      const send = chrome.runtime.sendNativeMessage;
      let userWindow;
      chrome.runtime.sendNativeMessage = async (host, msg) => {
        if (msg.type !== "claim") return send(host, msg);
        const [win] = await chrome.windows.getAll({windowTypes:["normal"], populate:true});
        userWindow = win.id;
        await chrome.tabs.create({windowId:win.id, url:"about:blank", active:false});
        await chrome.tabs.update(win.tabs[0].id, {url:chrome.runtime.getURL("background.html")});
        return {ok:false};
      };
      try {
        await serial(() => begin(token, undefined, true));
        return userWindow;
      } finally { chrome.runtime.sendNativeMessage = send; }
    }""", secrets.token_hex(16))
    assert len(context.pages) == 2
    owned_by_user = next(page for page in context.pages if page.url != "about:blank")
    owned_by_user.wait_for_url(permission_url)
    owned_by_user.close()
    result = scenario(context, worker, extension_id, "9.12", background=True)
    assert result["type"] == "result"
    reused = worker.evaluate(reservation)
    assert reused["window"] == ordinary and not reused["active"] and reused["tabs"] == 2, reused
    assert len(context.pages) == 1 and context.pages[0].url == "about:blank"


def waiting_window(context, worker, extension_id):
    waiting_url = f"chrome-extension://{extension_id}/waiting.html"
    result = scenario(context, worker, extension_id, "3.25", keep_open=True, alone=True)
    assert result["type"] == "result" and len(context.pages) == 1, result
    waiting = context.pages[0]
    waiting.wait_for_url(waiting_url)
    assert waiting.locator("h1").inner_text() == "宿舍电量查询已完成"
    assert not waiting.locator("script, link, img, iframe, object").count()
    first_id = worker.evaluate("async () => (await chrome.tabs.query({}))[0].id")
    scenario(context, worker, extension_id, "7.11", keep_open=True)
    assert context.pages == [waiting] and waiting.url == waiting_url
    assert worker.evaluate("async () => (await chrome.tabs.query({}))[0].id") == first_id
    ordinary = context.new_page()
    waiting.close()
    scenario(context, worker, extension_id, "1.07", keep_open=True)
    assert context.pages == [ordinary] and ordinary.url == "about:blank"


def cleanup_cases(worker):
    # Simulate closing the sole tab without terminating our real test browser.
    # The actual worker selects the operation and handles the desktop reply.
    outcomes = worker.evaluate("""async () => {
      const tabs = chrome.tabs, windows = chrome.windows, runtime = chrome.runtime;
      const original = {get: tabs.get, update: tabs.update, remove: tabs.remove,
                        getAll: windows.getAll, native: runtime.sendNativeMessage,
                        execute: chrome.scripting.executeScript};
      const run = async (variant) => {
        const requests = [];
        const tab = {id: 9, windowId: 3, url: ENTRY, status: "complete"};
        const job = {token: "test", tabs: [9], active: 9, documents: {9: "doc"},
                     keepEdgeOpen: variant !== "disabled", interactive: false};
        if (variant === "pending") tab.pendingUrl = "https://example.test/";
        if (variant === "hidden-pending") tab.status = "loading";
        if (variant === "navigated") tab.url = "https://example.test/";
        if (variant === "closed-active-with-opener") {
          job.tabs.unshift(8);
          tab.id = 8;
          tabs.get = async id => id === 8 ? tab : null;
        } else if (variant === "closed") tabs.get = async () => { throw new Error("Tab gone"); };
        else tabs.get = async () => tab;
        windows.getAll = async () => [{id: 3, tabs: [tab]}, ...(
          variant === "two-windows" ? [{id: 4, tabs: [{id: 10}]}] : [])];
        chrome.scripting.executeScript = async () => variant === "new-document" ? [] : [{result: true}];
        tabs.update = async (id, props) => requests.push([id, props.url === WAITING ? "wait" : "other"]);
        tabs.remove = async id => requests.push([id, "close"]);
        runtime.sendNativeMessage = async () => ({ok: variant !== "rejected", active: false});
        if (variant === "cancelled") await isStillActive(job);
        else await finish(job, {type: variant === "error" ? "error" : "result"}).catch(e => {
          if (variant !== "rejected") throw e;
        });
        return requests;
      };
      try {
        const results = {};
        for (const variant of ["accepted", "disabled", "rejected", "cancelled", "error", "pending",
                               "hidden-pending", "navigated", "new-document", "two-windows", "closed",
                               "closed-active-with-opener"]) {
          results[variant] = await run(variant);
        }
        return results;
      } finally {
        tabs.get = original.get; tabs.update = original.update; tabs.remove = original.remove;
        windows.getAll = original.getAll; runtime.sendNativeMessage = original.native;
        chrome.scripting.executeScript = original.execute;
      }
    }""")
    assert outcomes.pop("accepted") == [[9, "wait"]]
    assert outcomes.pop("closed-active-with-opener") == [[8, "close"]]
    for case in ("disabled", "rejected", "cancelled", "error", "two-windows"):
        assert outcomes.pop(case) == [[9, "close"]], case
    assert all(result == [] for result in outcomes.values()), outcomes


def navigation_ownership(context, worker):
    """Edge hides cross-origin URLs for which the extension has no host grant."""
    start = "https://epay.ecnu.edu.cn/test-owned"
    target = "https://example.test/user-page"
    pending = []
    page = context.new_page()
    page.route(start, lambda route: route.fulfill(content_type="text/html", body="<p>Test page</p>"))
    page.route(target, lambda route: pending.append(route))
    try:
        page.goto(start)
        job = worker.evaluate("""async start => {
          const [tab] = await chrome.tabs.query({url: start});
          const [frame] = await chrome.scripting.executeScript({target: {tabId: tab.id}, func: () => true});
          return {tabs: [tab.id], active: tab.id, documents: {[tab.id]: frame.documentId}};
        }""", start)
        assert worker.evaluate("job => canCleanTab(job, job.active)", job)
        page.evaluate("url => { setTimeout(() => location.assign(url)); }", target)
        deadline = time.monotonic() + 5
        while not pending and time.monotonic() < deadline:
            worker.evaluate("1")
            time.sleep(0.05)
        assert pending
        assert not worker.evaluate("job => canCleanTab(job, job.active)", job)
        pending.pop().fulfill(content_type="text/html", body="<p>User page</p>")
        page.wait_for_url(target)
        assert not worker.evaluate("job => canCleanTab(job, job.active)", job)
        page.goto(start)
        assert not worker.evaluate("job => canCleanTab(job, job.active)", job)
    finally:
        if pending:
            pending.pop().abort()
        page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("edge", type=Path, nargs="?", help="optional path to msedge.exe")
    run(parser.parse_args().edge)
