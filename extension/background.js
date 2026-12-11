"use strict";

const access = {permissions: ["background"]};
const statusText = document.getElementById("status");
const grant = document.getElementById("grant");
const revoke = document.getElementById("revoke");

async function showPermission() {
  const allowed = await chrome.permissions.contains(access);
  statusText.textContent = allowed ? "已授权。现在可以关闭此页。" : "尚未授权。";
  grant.hidden = allowed;
  revoke.hidden = !allowed;
}

if (isMicrosoftEdge()) {
  grant.onclick = async () => {
    try {
      const allowed = await chrome.permissions.request(access);
      await showPermission();
      if (!allowed) statusText.textContent = "尚未授权。你可以再次点击“允许后台运行”。";
    } catch {
      statusText.textContent = "授权未完成。你可以再次点击“允许后台运行”。";
    }
  };
  revoke.onclick = async () => {
    try {
      await chrome.permissions.remove(access);
      await showPermission();
    } catch {
      statusText.textContent = "撤销未完成。请重试。";
    }
  };
  chrome.permissions.onAdded.addListener(showPermission);
  chrome.permissions.onRemoved.addListener(showPermission);
  showPermission().catch(() => { statusText.textContent = "无法读取权限。请重新打开此页。"; });
} else {
  statusText.textContent = "请在 Microsoft Edge 中打开此页。";
}
