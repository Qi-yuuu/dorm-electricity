// This function and runCampusPortal live inside the native host's eval
// closure. Only the current document can receive its outstanding reply.
function startWebViewPortal(job, post) {
  "use strict";
  if (window !== window.top ||
      !["https://epay.ecnu.edu.cn", "https://sso.ecnu.edu.cn"].includes(location.origin)) return;
  // The independent profile may use a different credential provider. In a
  // visible query the school owns the whole login, including method choice.
  if (job.interactive && location.origin === "https://sso.ecnu.edu.cn") return;
  const bridge = window.chrome?.webview;
  if (!bridge || typeof post !== "function") return;
  const marker = Symbol.for("cn.ecnu.dorm_electricity.webview");
  if (window[marker]) return;
  Object.defineProperty(window, marker, {value: true, configurable: true});

  let request = 0;
  let pending = null;
  let active = true;
  function receive(event) {
    const data = event.data;
    if (!pending || data?.token !== job.token || data.document !== job.document ||
        data.request !== pending.request || typeof data.ok !== "boolean") return;
    pending.complete(data.ok, data.path);
  }
  function leave() {
    active = false;
    if (pending) pending.complete(false);
    delete window[marker];
  }
  function send(message) {
    if (!active || pending) return Promise.resolve({ok: false});
    if (message.type === "context") return Promise.resolve({...job, ok: true});
    return new Promise((resolve, reject) => {
      request++;
      // An options reply comes from the user's next choice in the desktop UI.
      const selecting = message.type === "options";
      const timer = setTimeout(() => {
        pending = null;
        reject(new Error("查询窗口未收到桌面程序的确认。"));
      }, selecting ? 360000 : 15000);
      pending = {request, complete(ok, path) {
        clearTimeout(timer);
        pending = null;
        resolve(selecting ? {ok, path} : {ok});
      }};
      try {
        post({...message, token: job.token, document: job.document, request});
      } catch {
        clearTimeout(timer);
        pending = null;
        reject(new Error("查询窗口无法连接桌面程序。"));
      }
    });
  }
  bridge.addEventListener("message", receive);
  window.addEventListener("pagehide", leave, {once: true});
  runCampusPortal(send).finally(() => {
    bridge.removeEventListener("message", receive);
  });
}
