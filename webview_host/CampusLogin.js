(function (student, password, submit) {
  "use strict";
  submit = submit === true;
  // The host probes, fills and finally clicks. Keep only the references
  // to the original controls while the framework refreshes the button.
  const service = "https://epay.ecnu.edu.cn/epaycas/j_spring_cas_security_check";
  const login = "https://sso.ecnu.edu.cn/login";
  function trusted() {
    const url = new URL(location.href);
    return window === window.top && !url.username && !url.password &&
      url.origin + url.pathname === login && !url.href.includes("#") &&
      /^\?service=[^&]+$/.test(url.search) && url.searchParams.get("service") === service;
  }
  function shown(node) {
    if (!node || !node.isConnected || node.closest("[hidden],[aria-hidden=true],[inert]")) return false;
    const box = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    return box.width > 0 && box.height > 0 && style.visibility === "visible" && style.opacity !== "0";
  }
  const visible = selector => [...document.querySelectorAll(selector)].filter(shown);
  const label = node => node.textContent.replace(/\s/g, "");
  const blocked = node => node.matches(":disabled,[aria-disabled=true],[aria-busy=true],.ant-btn-loading");
  const challenge = () => visible("dialog,[role=dialog],[role=alert],.ant-modal,.ant-message-notice," +
    ".normal-toast,.ant-alert-message,.yidun_popup,.yidun_panel,[class*=captcha i]," +
    "iframe,textarea,select,input[autocomplete=one-time-code]").length > 0;
  const probe = !submit && student === "" && password === "";
  const pending = window.__ecnuDormLoginControls;
  if (!trusted() || challenge() || (!!pending !== submit) || pending?.used) return "manual";
  if (pending) pending.used = true;

  const tabs = visible("[role=tab]").filter(tab => /^账号密码(Account)?$/.test(label(tab)));
  if (tabs.length !== 1 || blocked(tabs[0])) return probe ? "wait" : "manual";
  const tab = tabs[0];
  if (tab.getAttribute("aria-selected") !== "true") {
    if (!probe || tab.getAttribute("aria-selected") !== "false") return "manual";
    tab.click();
    return "wait";
  }
  const forms = document.querySelectorAll("form#normalLoginForm");
  if (forms.length !== 1 || !shown(forms[0])) return probe ? "wait" : "manual";
  const form = forms[0];
  const user = form.querySelector("input#nameInput[name=username]");
  const secret = form.querySelector(".passwordInput input[type=password]");
  const button = form.querySelector("button#submitBtn");
  const controls = [tab, form, user, secret, button];
  if (!controls.every(shown)) return probe ? "wait" : "manual";

  function valid() {
    return trusted() && !challenge() && controls.every(shown) &&
      tab.getAttribute("aria-selected") === "true" && form.closest("app-login-normal") &&
      form.method === "post" && form.action === login && !form.target &&
      !document.querySelector("base[target]") && !blocked(form) &&
      [user, secret, button].every(el => el.form === form && !blocked(el)) &&
      user.type === "text" && secret.type === "password" && !user.readOnly && !secret.readOnly &&
      visible("input").every(el => el === user || el === secret) &&
      button.type === "submit" && label(button) === "立即登录" &&
      !button.matches("[formmethod],[formaction],[formtarget]");
  }
  if (!valid()) return "manual";
  if (probe) return "ready";
  if (submit) {
    // After Angular has updated, only click the same enabled button on the
    // original form. Leave validation and any additional checks to the site.
    if (user.value !== pending.student || !controls.every((node, i) => node === pending.nodes[i]) ||
        button.classList.contains("disabled")) return "manual";
    button.click();
    return "submitted";
  }
  if (!student || !password || /[\r\n]/.test(student) || /[\r\n]/.test(password) ||
      (user.maxLength >= 0 && student.length > user.maxLength) ||
      (secret.maxLength >= 0 && password.length > secret.maxLength)) return "manual";
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  function fill(node, value) {
    setter.call(node, value);
    node.dispatchEvent(new Event("input", {bubbles: true}));
    node.dispatchEvent(new Event("change", {bubbles: true}));
  }
  fill(user, student);
  if (!valid() || user.value !== student) return "manual";
  fill(secret, password);
  window.__ecnuDormLoginControls = {nodes: controls, student, used: false};
  return "filled";
})
