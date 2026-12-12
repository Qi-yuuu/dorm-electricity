"""Offline WebView2 account-form checks using Playwright and installed Edge.

Run with python tests/campus_login_flow.py. No real profiles, credentials,
network requests or Windows Credential Manager entries are used.
"""

from pathlib import Path

from playwright.sync_api import sync_playwright


TESTS = Path(__file__).resolve().parent
LOGIN = (TESTS.parent / "webview_host" / "CampusLogin.js").read_text(encoding="utf-8")
FIXTURE = (TESTS / "campus_login_fixture.html").read_text(encoding="utf-8")
URL = ("https://sso.ecnu.edu.cn/login?service=https:%2F%2Fepay.ecnu.edu.cn"
       "%2Fepaycas%2Fj_spring_cas_security_check")


def run(page):
    def open_form(url=URL):
        page.goto(url)
        page.wait_for_function("window.submissions === 0")

    def call(*args, frame=page):
        return frame.evaluate("args => (" + LOGIN + ")(...args)", list(args))

    def probe():
        return call("", "")

    def fill():
        return call("1111111111", "Fake'\\\"</script>&")

    def click():
        return call("", "", True)

    def untouched():
        assert page.evaluate("window.submissions === 0 && window.fieldEdits === 0")

    for url in (URL, URL.replace("https:%2F", "https%3A%2F")):
        open_form(url)
        page.locator("#passkey").click()
        assert probe() == "wait"
        assert probe() == probe() == "ready"
        untouched()
        assert click() == "manual"  # no preceding fill
        assert fill() == "filled"
        assert fill() == "manual"
        page.wait_for_selector("#submitBtn:not(.disabled)")
        assert click() == "submitted"
        assert click() == "manual"
        assert page.evaluate("window.submissions === 1 && window.fieldEdits === 2")
    print("PASS: normal tab, asynchronous button, probe without edits, one submit only")

    for url in (
        URL.replace("https://", "http://"),
        URL.replace("sso.", "epay."),
        URL.replace("sso.", "sso.example."),
        URL.replace("sso.ecnu.edu.cn", "sso.ecnu.edu.cn:444"),
        URL.replace("/login?", "/login/other?"),
        URL.replace("epay.", "other."),
        URL + "&service=https%3A%2F%2Fexample.org",
        URL + "&extra=true",
        URL + "#login",
    ):
        open_form(url)
        assert probe() == fill() == "manual"
        untouched()
    open_form()
    with page.expect_event("framenavigated", predicate=lambda frame: frame.url == URL) as iframe:
        page.evaluate("url => {const frame = document.createElement('iframe');"
                      "frame.src = url; document.body.append(frame)}", URL)
    assert call("", "", frame=iframe.value) == "manual"
    assert call("1111111111", "fake", frame=iframe.value) == "manual"
    untouched()
    print("PASS: origin, path, service, duplicate parameters and iframe checks")

    challenges = (
        "document.body.insertAdjacentHTML('beforeend','<input autocomplete=one-time-code>')",
        "document.body.insertAdjacentHTML('beforeend','<dialog open>请进行二次验证</dialog>')",
        "document.body.insertAdjacentHTML('beforeend','<div class=yidun_popup>验证码</div>')",
        "document.body.insertAdjacentHTML('beforeend','<div role=alert>登录失败</div>')",
    )
    for setup in challenges + (
        "form.action = 'https://epay.ecnu.edu.cn/login'",
        "form.method = 'GET'",
        "form.target = '_blank'",
        "button.formAction = 'https://other.example/'",
        "button.disabled = true",
        "form.after(form.cloneNode(true))",
        "form.querySelector('[type=password]').type = 'text'",
        "form.querySelector('[type=password]').readOnly = true",
        "form.querySelector('[type=password]').maxLength = 2",
    ):
        open_form()
        page.evaluate("() => { const form = document.querySelector('#normalLoginForm');"
                      "const button = form.querySelector('button');" + setup + " }")
        assert fill() == "manual", setup
        untouched()
    print("PASS: ambiguous or unexpected form, alternate targets and verification prompts")

    for setup in challenges + (
        "document.querySelector('#nameInput').value = 'other'",
        "document.querySelector('#submitBtn').classList.add('disabled')",
        "document.querySelector('#submitBtn').disabled = true",
        "document.querySelector('#passkey').click()",
        "document.querySelector('#normalLoginForm').action = 'https://other.example/'",
        "document.querySelector('#submitBtn').replaceWith(document.querySelector('#submitBtn').cloneNode(true))",
        "history.replaceState({}, '', '/another')",
    ):
        open_form()
        assert probe() == "ready"
        assert fill() == "filled"
        page.wait_for_selector("#submitBtn:not(.disabled)")
        page.evaluate(setup)
        assert click() == "manual", setup
        assert page.evaluate("window.submissions === 0")
    print("PASS: no click after late challenge, disabled button, replaced controls or navigation")


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        context = browser.new_context(offline=True, service_workers="block")
        context.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8",
                                                          body=FIXTURE))
        run(context.new_page())
        browser.close()
