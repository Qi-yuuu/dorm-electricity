"use strict";

(async () => {
  const status = document.getElementById("status");
  if (!isMicrosoftEdge()) {
    status.textContent = "宿舍电量扩展仅支持 Microsoft Edge。";
    return;
  }
  if (location.search === "?pending") return;
  const token = location.hash.slice(1);
  // Avoid leaving a one-time request identifier in this page's history entry.
  history.replaceState(null, "", location.pathname);
  if (!/^[a-f0-9]{32}$/.test(token)) {
    status.textContent = "请在宿舍电量桌面程序中点击“立即查询”。";
    return;
  }
  try {
    const reply = await chrome.runtime.sendMessage({type: "launch", token});
    if (!reply?.ok) status.textContent = reply?.message || "桌面程序未接受本次查询。";
  } catch {
    status.textContent = "无法连接桌面程序。请打开宿舍电量设置，确认已在 Edge 中启用扩展。";
  }
})();
