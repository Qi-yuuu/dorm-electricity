// A one-shot, tab-scoped acknowledgement of the notice shown immediately
// after choosing electricity. sessionStorage also covers a same-tab redirect.
(() => {
  "use strict";
  // This script also runs in the page's MAIN world, independently of the worker.
  if (!navigator.userAgentData?.brands?.some(({brand}) => brand === "Microsoft Edge") &&
      !/\bEdg\//.test(navigator.userAgent)) return;
  const key = "ecnu-dorm-notice-until";
  const expires = Number(sessionStorage.getItem(key));
  if (!(expires > Date.now() && expires <= Date.now() + 13000)) return;
  const originalAlert = window.alert;
  const originalConfirm = window.confirm;
  function restore() {
    if (window.alert === noticeAlert) window.alert = originalAlert;
    if (window.confirm === noticeConfirm) window.confirm = originalConfirm;
    if (Number(sessionStorage.getItem(key)) === expires) sessionStorage.removeItem(key);
  }
  function armed() {
    return Date.now() < expires && Number(sessionStorage.getItem(key)) === expires;
  }
  function noticeAlert(text) {
    if (!armed()) return originalAlert.call(window, text);
    restore();
  }
  function noticeConfirm(text) {
    const message = String(text);
    const notice = /提示|须知|延迟|核对|房间|宿舍|用电系统/.test(message);
    const transaction = /确认(?:缴费|支付|付款|充值|购电)|是否.*(?:支付|付款|充值|缴费)|扣款|提交订单|元整|[\d.]\s*元/.test(message);
    if (!armed() || !notice || transaction) return originalConfirm.call(window, text);
    restore();
    return true;
  }
  window.alert = noticeAlert;
  window.confirm = noticeConfirm;
  setTimeout(restore, expires - Date.now());
})();
