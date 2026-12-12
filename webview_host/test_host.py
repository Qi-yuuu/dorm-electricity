"""Exercise the compiled host with a local HTTPS fixture and a fresh WebView2 profile."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Queue
import secrets
import ssl
import subprocess
import tempfile
import threading
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://epay.ecnu.edu.cn"
SSO = "https://sso.ecnu.edu.cn"
DELAY_NOTICE = "友情提醒：购电（水）会有数分钟到一小时不等的到账延迟，请关注房间剩余电（水）量，提前购买。"


def certificate(directory):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "epay.ecnu.edu.cn")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("epay.ecnu.edu.cn"),
                                                       x509.DNSName("sso.ecnu.edu.cn")]), False)
            .sign(key, hashes.SHA256()))
    pem = directory / "localhost.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) +
                    key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    public_key = key.public_key().public_bytes(serialization.Encoding.DER,
                                               serialization.PublicFormat.SubjectPublicKeyInfo)
    return pem, base64.b64encode(hashlib.sha256(public_key).digest()).decode()


def check(directory, inspect_notice=None):
    mode = "portal"
    arrivals = []
    session_value = secrets.token_hex(8)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/epaycas/" and mode != "portal":
                self.send_response(302)
                self.send_header("Location", SSO + "/mock-sso")
                self.end_headers()
                return
            if self.path == "/mock-sso" and mode == "redirect":
                self.send_response(302)
                self.send_header("Location", ORIGIN + "/after-login")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html;charset=utf-8")
            if self.path in ("/epaycas/", "/after-login"):
                incoming = SimpleCookie(self.headers.get("Cookie", ""))
                arrivals.append(incoming.get("demo_session") is not None and
                                incoming["demo_session"].value == session_value)
                self.send_header("Set-Cookie", f"demo_session={session_value}; Path=/; Secure; HttpOnly; SameSite=Lax")
            self.end_headers()
            body = "<!doctype html><title>Offline fixture</title>"
            if self.path == "/mock-sso" and mode == "challenge":
                body += "<script>navigator.credentials.get({publicKey:{challenge:new Uint8Array(32)}}).catch(()=>{});</script>"
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    pem, pin = certificate(directory)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(pem)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_port
        env = os.environ.copy()
        env.pop("WEBVIEW2_USER_DATA_FOLDER", None)
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            '--disable-background-networking --no-proxy-server '
            f'--ignore-certificate-errors-spki-list={pin} '
            f'--host-resolver-rules="MAP epay.ecnu.edu.cn 127.0.0.1:{port},'
            f'MAP sso.ecnu.edu.cn 127.0.0.1:{port},MAP * ~NOTFOUND"'
        )
        process = subprocess.Popen([ROOT / "build/webview-host/DormWebViewHost.exe",
                                    "--profile", directory / "profile"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                   encoding="utf-8", env=env)
        events = Queue()

        def read():
            for line in process.stdout:
                events.put(json.loads(line))
            events.put({"event": "exited"})

        def send(op, **data):
            process.stdin.write(json.dumps({"op": op, **data}, ensure_ascii=False) + "\n")
            process.stdin.flush()

        def expect(name):
            event = events.get(timeout=20)
            assert event["event"] == name, event
            return event

        def start(key, interactive=False):
            send("start", token=key, interactive=interactive)
            doc = expect("document")
            assert doc["origin"] == ORIGIN and doc["token"] == key, doc
            return doc["document"]

        def query_script(key):
            return ("chrome.webview.addEventListener('message',e=>{if(e.data.request===1 && e.data.ok) "
                    "post({token:" + json.dumps(key) + ",request:2,type:'result',value:'41.5'});});"
                    "post({token:" + json.dumps(key) + ",request:1,type:'phase',phase:'form'});")

        def dialog(kind, text, *, armed=True, succeeds=True, interactive=False, button=None):
            key = secrets.token_hex(8)
            doc = start(key, interactive)
            report = ("post({type:'result',token:" + json.dumps(key) +
                      ",request:2,value:allowed?'1':'0'});")
            invoke = ("const allowed = (window." + kind + "(" + json.dumps(text) + ")" +
                      ("===undefined" if kind == "alert" else "===true") + ");" + report)
            if armed:
                script = ("chrome.webview.addEventListener('message', e=>{if(e.data.ok){" + invoke + "}}, {once:true});"
                          "post({type:'phase',token:" + json.dumps(key) + ",request:1,phase:'form'});")
            else:
                script = "setTimeout(()=>{" + invoke + "},0);"
            send("eval", token=key, document=doc, script=script)
            if armed:
                assert expect("message")["data"]["phase"] == "form"
                send("reply", token=key, document=doc, request=1, ok=True)
            if button is not None:
                assert interactive and inspect_notice
                inspect_notice(process.pid, text, button)
            result = expect("message" if succeeds else "error")
            if succeeds:
                assert result["data"]["value"] == "1", result
            else:
                assert text not in json.dumps(result, ensure_ascii=False), "School text leaked into IPC"
            send("idle", token=key)

        threading.Thread(target=read, daemon=True).start()
        try:
            expect("ready")
            first = start("first")
            send("eval", token="first", document=first, script=query_script("first"))
            phase = expect("message")
            assert phase["data"]["document"] == first and phase["data"]["phase"] == "form", phase
            send("reply", token="first", document=first, request=1, ok=True)
            assert expect("message")["data"]["value"] == "41.5"
            send("idle", token="first")
            mode = "redirect"
            second = start("second")
            assert first != second and arrivals == [False, True], arrivals
            send("eval", token="second", document=first,
                 script="post({token:'second',type:'unexpected',request:100});")
            send("eval", token="second", document=second, script=query_script("second"))
            assert expect("message")["data"]["phase"] == "form"
            send("idle", token="second")
            mode = "challenge"
            send("start", token="third", interactive=False)
            assert expect("login_required")["token"] == "third"
            send("idle", token="third")
            mode = "portal"
            # The option message is scoped to a manual catalog session. A
            # delayed ACK selects the next parent; no query action is allowed.
            send("start", token="catalog", interactive=True, catalog=True)
            doc = expect("document")["document"]
            send("eval", token="catalog", document=doc, script="""
                const send = data => post({token:'catalog', ...data});
                chrome.webview.addEventListener('message', ({data}) => {
                    if (!data.ok) return;
                    if (data.request === 1) {
                        send({request:2, type:'phase', phase:'read'});
                        send({request:3, type:'result', value:'42'});
                        send({request:4, type:'options', path:[], options:['乙','甲'], other:'discard'});
                    } else if (data.request === 4) {
                        send({request:5, type:'options', path:data.path, options:['南楼', '东楼']});
                    } else if (data.request === 5) {
                        send({request:6, type:'options', path:data.path, options:['重复','重复']});
                    }
                });
                send({request:1, type:'phase', phase:'form'});
            """)
            assert expect("message")["data"]["phase"] == "form"
            send("reply", token="catalog", document=doc, request=1, ok=True)
            catalog = expect("message")["data"]
            assert catalog["request"] == 4 and catalog["path"] == [] and catalog["options"] == ["乙", "甲"]
            assert "other" not in catalog
            send("reply", token="catalog", document=doc, request=4, ok=True, path=["乙"])
            buildings = expect("message")["data"]
            assert buildings["path"] == ["乙"] and buildings["options"] == ["南楼", "东楼"]
            send("reply", token="catalog", document=doc, request=5, ok=True, path=["乙", "南楼"])
            assert expect("error")["token"] == "catalog"
            send("idle", token="catalog")
            print("PASS: catalog-only IPC, ordered option lists, deferred parent path, duplicate rejection.")
            educational = "校园缴费支持多种支付方式，充值后可再次查看。"
            unknown = "请阅读校内服务说明后继续。"
            financial = "请核对房间并确认支付 50 元。"
            dialog("alert", educational)
            dialog("alert", "订单金额 50 元。", succeeds=False)
            dialog("alert", "系统异常，请稍后再试。", succeeds=False)
            dialog("alert", educational, armed=False, succeeds=False)
            dialog("confirm", "请核对房间信息")
            dialog("confirm", DELAY_NOTICE)
            dialog("confirm", DELAY_NOTICE.replace("：", ":\n").replace("（水）", "(水)"))
            dialog("confirm", DELAY_NOTICE, armed=False, succeeds=False)
            dialog("confirm", DELAY_NOTICE + "立即购电？", succeeds=False)
            dialog("confirm", DELAY_NOTICE + "确认支付 50 元？", succeeds=False)
            dialog("confirm", financial, succeeds=False)
            dialog("confirm", unknown, succeeds=False)
            if inspect_notice is not None:
                dialog("alert", educational, armed=False, interactive=True, button="确定")
                dialog("alert", "订单金额 50 元。", interactive=True, button="确定", succeeds=False)
                dialog("confirm", financial, interactive=True, button="确定", succeeds=False)
                dialog("confirm", unknown, interactive=True, button="否，停止查询", succeeds=False)
                dialog("confirm", unknown, succeeds=False)
                dialog("confirm", unknown, interactive=True, button="是，继续查询")
                dialog("confirm", unknown)
                dialog("confirm", unknown+"（新）", succeeds=False)
                dialog("confirm", unknown, armed=False, succeeds=False)
                print("PASS: read-only notice text, explicit rejection, manual approval and scoped exact-text reuse.")
            send("quit")
            assert process.wait(timeout=8) == 0
            print("PASS: real WebView2 IPC, per-document ACK, stale-document rejection, session cookie,"
                  " background SSO redirect, and unattended credential challenge.")
        finally:
            if process.poll() is None:
                send("quit")
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            process.stdin.close()
            process.stdout.close()
            server.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="webview-host-test-", dir=ROOT / "build") as folder:
        check(Path(folder))
        # The runtime can finish writing this private profile just after the host exits.
        time.sleep(1)
