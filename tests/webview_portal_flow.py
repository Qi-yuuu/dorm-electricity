"""Exercise the standalone portal in Edge with an in-memory WebView2 message bridge.

    python tests/webview_portal_flow.py

All school responses are local fixtures. No campus account is used.
"""

from pathlib import Path
import sys

from playwright.sync_api import sync_playwright


TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
from dorm_electricity.webview_portal import make_script


PORTAL = "https://epay.ecnu.edu.cn/epaycas/"
SSO = "https://sso.ecnu.edu.cn/login?mode=handshake"
TOKEN = "ab" * 16
DOCUMENT = "12" * 16
CONFIG = {"student_id": "000000", "area": "普陀校外公寓", "building": "同普路1号楼",
          "floor": "4", "room": "1403"}


def inject(page, *, phase="entry", interactive=True, document=DOCUMENT, config=CONFIG, catalog=False):
    script = make_script(token=TOKEN, document=document, config={} if catalog else config, phase=phase,
                         login_clicked=False, interactive=interactive, catalog=catalog)
    page.evaluate("(function(post){" + script + "})(data => window.sent.push(data))")


def message(page, count, kind, document=DOCUMENT):
    page.wait_for_function("n => window.sent.length >= n", arg=count, timeout=15000)
    value = page.evaluate("n => window.sent[n-1]", count)
    assert (value["token"], value["document"], value["request"], value["type"]) == (
        TOKEN, document, count, kind), value
    return value


def reply(page, original, **changes):
    ack = {key: original[key] for key in ("token", "document", "request")}
    ack.update({"ok": True, **changes})
    page.evaluate("ack => chrome.webview.dispatchEvent(new MessageEvent('message', {data:ack}))", ack)


def paced_selection_flow(page):
    """The second room load keeps the labels but replaces the backend IDs."""
    page.goto(PORTAL)
    page.evaluate("""roomLabel => {
        const form = document.getElementById("dorm");
        const room = document.getElementById("room");
        form.hidden = false;
        window.steps = [];
        form.addEventListener("change", ({target}) => {
            steps.push([target.id, performance.now(), target.value]);
        });
        document.getElementById("floor").onchange = () => {
            room.replaceChildren(new Option("请选择", ""), new Option(roomLabel, "previous"));
            setTimeout(() => {
                room.options[1].value = "current";
                window.idsReadyAt = performance.now();
            }, 450);
        };
        document.getElementById("query").addEventListener("click", () => {
            steps.push(["query", performance.now(), room.value]);
        });
    }""", CONFIG["room"])
    inject(page, phase="form", interactive=False)
    request = message(page, 1, "phase")
    assert request["phase"] == "read"
    reply(page, request)
    result = message(page, 2, "result")
    reply(page, result)
    steps = page.evaluate("window.steps")
    assert [name for name, _, _ in steps] == ["area", "building", "floor", "room", "query"], steps
    assert [value for _, _, value in steps[-2:]] == ["current", "current"], steps
    assert steps[-2][1] - page.evaluate("window.idsReadyAt") >= 600, steps
    gaps = [round(after[1] - before[1]) for before, after in zip(steps, steps[1:])]
    assert min(gaps) >= 600, gaps
    print(f"PASS: fresh room IDs and paced selection through query, gaps in ms: {gaps}.")


def navigation_flow(context, page, fixture):
    base = "https://epay.ecnu.edu.cn/steps/"
    pages = {
        "menu": '<a href="type">水电缴费</a>',
        "type": '<a href="room">用电缴费</a>',
        "room": fixture.replace("</html>", """<script>
            document.getElementById('dorm').hidden = false;
            document.getElementById('query').onclick = () => location.assign('result');
            </script></html>"""),
        "result": '<p>剩余电量：17.25 度</p>',
    }
    context.route(base + "*", lambda route: route.fulfill(
        content_type="text/html; charset=utf-8", body=pages[route.request.url.rsplit("/", 1)[-1]]))
    page.goto(base + "menu")
    previous = None
    for phase, next_phase, document, next_path in (
        ("entry", "type", "first", "type"), ("type", "form", "second", "room"),
        ("form", "read", "third", "result")
    ):
        inject(page, phase=phase, document=document)
        change = message(page, 1, "phase", document)
        assert change["phase"] == next_phase
        if previous:
            current_url = page.url
            reply(page, previous)
            assert page.url == current_url
        reply(page, change)
        page.wait_for_url(base + next_path)
        previous = change
    inject(page, phase="read", document="last")
    reading = message(page, 1, "result", "last")
    assert reading["value"] == "17.25"
    reply(page, reading)


def catalog_flow(context, page, events):
    url = PORTAL + "catalog"
    html = """<button onclick="this.hidden=true; nextStep.hidden=false">水电缴费</button>
        <button id="nextStep" hidden onclick="this.hidden=true; dorm.hidden=false">用电缴费</button>
        <button onclick="console.log('wrong query')">查询</button>
        <iframe id="dorm" hidden src="options"></iframe>"""
    context.route(url, lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
    context.route(PORTAL + "options", lambda r: r.fulfill(content_type="text/html; charset=utf-8",
                                                         path=TESTS / "catalog_fixture.html"))
    page.goto(url)
    events.clear()
    inject(page, catalog=True)
    for number, phase in enumerate(("type", "form"), 1):
        step = message(page, number, "phase")
        assert step["phase"] == phase
        reply(page, step)
    step = message(page, 3, "options")
    assert step["path"] == [] and step["options"] == ["北区", "南区"]
    reply(page, step, request=100, path=["北区"])  # Ignore a stale desktop response.
    for number, (path, options) in enumerate((
        (["南区"], ["一号楼", "三号楼乙", "二号楼"]),
        (["南区", "一号楼"], ["B1", "一层", "阁楼"]),
        (["南区", "一号楼", "B1"], ["001室", "001", "020A"]),
        (["南区", "一号楼", "阁楼"], ["A-01", "A-03"]),
        (["北区"], ["一号楼", "旧楼"]),
    ), 4):
        reply(page, step, path=path)
        step = message(page, number, "options")
        assert step["path"] == path and step["options"] == options, step
    reply(page, step, ok=False)
    assert page.evaluate("window.sent.length") == 8 and not events, events

    # Select a non-default building while the school is still fetching floors
    # for the district's default building. Those old floors must not be sent.
    page.goto(url)
    page.evaluate("dorm.hidden = false")
    inject(page, catalog=True, phase="form")
    reply(page, message(page, 1, "options"), path=["南区"])
    reply(page, message(page, 2, "options"), path=["南区", "三号楼乙"])
    floors = message(page, 3, "options")
    assert floors["options"] == ["底层", "二层"] and not events, floors
    reply(page, floors, ok=False)

    # Duplicate, malformed and oversized option lists must never reach the host.
    for labels in (["南区"], ["A" * 81], [str(n) for n in range(255)]):
        page.goto(url)
        page.evaluate("""labels => {
            dorm.hidden = false;
            const select = dorm.contentDocument.querySelector("select");
            for (const label of labels) select.add(new Option(label, 'new'));
        }""", labels)
        inject(page, catalog=True, phase="form")
        error = message(page, 1, "error")
        assert "选项" in error["message"] and not events
        reply(page, error)

    # The first room on each branch is "001室". Select "001" exactly, then
    # verify that the query uses the new branch's actual option value.
    config = dict(CONFIG, area="南区", building="一号楼", floor="B1", room="001")
    for change_under_ack, error in (("label", "选择发生变化"), ("id", "页面已更新"), (None, None)):
        page.goto(url)
        page.evaluate("dorm.hidden = false")
        inject(page, config=config, phase="form")
        request = message(page, 1, "phase")
        assert request["phase"] == "read"
        if change_under_ack == "label":
            page.evaluate("dorm.contentDocument.querySelector('#elcroom').selectedIndex = 2")
        elif change_under_ack == "id":
            page.evaluate("dorm.contentDocument.querySelector('#elcroom').selectedOptions[0].value = 'other-id'")
        reply(page, request)
        response = message(page, 2, "error" if error else "result")
        if error:
            assert error in response["message"] and not events, (response, events)
        else:
            assert response["value"] == "12.5" and events == ["catalog:query:new-1"], events
        reply(page, response)
    print("PASS: interactive four-level options, stale branch isolation, no catalog queries, exact room checks.")


def run():
    fixture = (TESTS / "portal_fixture.html").read_text(encoding="utf-8")
    fixture = fixture.replace("MOCK_LAYOUT", "bootstrap").replace("MOCK_RESULT", "0")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True,
                                     args=["--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND"])
        try:
            context = browser.new_context()
            context.add_init_script("""window.sent = [];
                Object.defineProperty(window.chrome, "webview", {value:new EventTarget()});""")
            context.route("**/*", lambda route: route.abort())
            context.route(PORTAL, lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=fixture))
            context.route(SSO, lambda route: route.fulfill(content_type="text/html; charset=utf-8",
                                                          path=TESTS / "sso_fixture.html"))
            page = context.new_page()
            events = []
            page.on("console", lambda entry: events.append(entry.text))

            def confirm(dialog):
                assert dialog.type == "confirm" and dialog.message == "请核对房间信息", dialog.message
                dialog.accept()

            page.on("dialog", confirm)
            page.goto(PORTAL)
            inject(page)
            inject(page)  # A duplicate DOMContentLoaded event cannot restart the same document.
            first = message(page, 1, "phase")
            assert first["phase"] == "type"
            for changed in ({"document": "previous"}, {"token": "cancelled"}, {"request": 23}):
                reply(page, first, **changed)
            assert events == [] and page.evaluate("window.sent.length") == 1
            reply(page, first)
            second = message(page, 2, "phase")
            assert second["phase"] == "form" and events == ["fixture:utilities"]
            reply(page, second)
            third = message(page, 3, "phase")
            assert third["phase"] == "read"
            assert events == ["fixture:utilities", "fixture:electricity", "fixture:confirmed", "fixture:area=普陀校外公寓",
                              "fixture:building=同普路1号楼", "fixture:floor=4", "fixture:room=1403"]
            reply(page, third)
            result = message(page, 4, "result")
            assert result["value"] == "0" and events[-1] == "fixture:query"
            reply(page, result)
            inject(page)
            assert page.evaluate("window.sent.length") == 4 and len(events) == 8

            page.goto(PORTAL)
            events.clear()
            inject(page, document="new", interactive=False)
            first = message(page, 1, "phase", "new")
            reply(page, first, ok=False)
            message(page, 2, "error", "new")
            assert not events

            page.goto(SSO)
            inject(page, interactive=False)
            stop = message(page, 1, "login_required")
            reply(page, stop)
            assert page.locator("#password").get_attribute("aria-selected") == "true"
            assert page.locator("#passwordForm input[name=username]").input_value() == "password-tab-id"

            page.goto(SSO)
            events.clear()
            inject(page)
            # The school itself restores its preferred tab. The standalone
            # adapter must leave the student free to choose another method.
            page.wait_for_function("document.querySelector('#webauthnLoginForm input')?.value === 'cached-student-id'")
            page.locator("#password").click()
            page.wait_for_timeout(3100)
            assert page.locator("#password").get_attribute("aria-selected") == "true"
            assert page.locator("#passwordForm input[name=username]").input_value() == "password-tab-id"
            assert page.evaluate("window.sent.length") == 0
            assert not any("submit" in item or "password-id-changed" in item for item in events), events
            # Simulate the school redirect after any successful login.
            navigation_flow(context, page, fixture)
            catalog_flow(context, page, events)
            paced_selection_flow(page)
            page.goto("data:text/html,<button>查询</button>")
            inject(page)
            assert page.evaluate("window.sent.length") == 0
            print("PASS: scoped campus DOM, zero balance, checked ACKs and automatic query after manual school login.")
        finally:
            browser.close()


if __name__ == "__main__":
    run()
