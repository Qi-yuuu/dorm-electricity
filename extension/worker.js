"use strict";

importScripts("platform.js");

const HOST = "cn.ecnu.dorm_electricity";
const SCHOOL = "https://epay.ecnu.edu.cn";
const SSO = "https://sso.ecnu.edu.cn";
const ENTRY = SCHOOL + "/epaycas/";
const LAUNCH = chrome.runtime.getURL("query.html");
const RESERVED = LAUNCH + "?pending";
const isReserved = (url) => url?.split("#", 1)[0] === RESERVED;
const WAITING = chrome.runtime.getURL("waiting.html");
const LOGIN_REQUIRED = chrome.runtime.getURL("login-required.html");
const SSO_GUARD = 1;
const isExpiryPage = (url) => url?.split("#", 1)[0] === LOGIN_REQUIRED;
const POLL = "quarter-hour";
const EXPIRY = "query-deadline";
const TOKEN = /^[a-f0-9]{32}$/;

// Service workers may stop between navigations. Session storage survives a
// worker restart and is cleared by Edge when the browser session ends.
let queue = Promise.resolve();
function serial(action) {
  const result = queue.then(action);
  queue = result.catch(() => {});
  return result;
}

const native = (message) => chrome.runtime.sendNativeMessage(HOST, {...message, browser: "edge"});
const readJob = async () => (await chrome.storage.session.get("job")).job;
const saveJob = (job) => chrome.storage.session.set({job});

function guardScheduledTabs(tabIds) {
  // Let CAS server redirects complete silently when its session is valid.
  // A terminal SSO response is redirected before its login document executes.
  return chrome.declarativeNetRequest.updateSessionRules({
    removeRuleIds: [SSO_GUARD],
    addRules: tabIds.length ? [{
      id: SSO_GUARD,
      priority: 1,
      action: {type: "redirect", redirect: {extensionPath: "/login-required.html"}},
      condition: {
        urlFilter: "|https://sso.ecnu.edu.cn/", resourceTypes: ["main_frame"],
        excludedResponseHeaders: [{header: "location"}], tabIds
      }
    }] : []
  });
}

function expiredLogin(job) {
  return finish(job, {type: "error", code: "login_required", message: "学校要求重新确认登录。请点“立即查询”，在 Edge 中确认通行密钥。"});
}

function schedulePoll() {
  const next = new Date();
  next.setMinutes(Math.floor(next.getMinutes() / 15) * 15, 5, 0);
  if (next.getTime() <= Date.now()) next.setMinutes(next.getMinutes() + 15);
  return chrome.alarms.create(POLL, {when: next.getTime()});
}

async function register() {
  await schedulePoll();
  await native({type: "ready"}).catch(() => {});
}

const getTab = (id) => chrome.tabs.get(id).catch(() => null);
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function settledTab(id) {
  const deadline = Date.now() + 1600;
  let tab = await getTab(id);
  while (tab?.status === "loading" && Date.now() < deadline) {
    if (tab.pendingUrl && tab.pendingUrl !== ENTRY && !isReserved(tab.pendingUrl) && !isExpiryPage(tab.pendingUrl)) break;
    await delay(50);
    tab = await getTab(id);
  }
  return tab;
}

function isLauncher(tab, token, reserved = false) {
  const matches = (url) => reserved ? isReserved(url) : url === LAUNCH || url === LAUNCH + "#" + token;
  return tab && (tab.pendingUrl ? matches(tab.pendingUrl) : tab.status !== "loading" && matches(tab.url));
}

async function canCleanTab(job, id) {
  const tab = await settledTab(id);
  if (!tab?.url || tab.pendingUrl) return false;
  // Edge may omit pendingUrl when the user navigates outside our two hosts.
  if (tab.status === "loading") return false;
  if (isLauncher(tab, job.token) || isReserved(tab.url) || isExpiryPage(tab.url)) return true;
  if (![SCHOOL, SSO].includes(new URL(tab.url).origin)) return false;
  const documentId = job.documents?.[id];
  if (documentId) {
    // A user may have navigated elsewhere on the same school host during
    // the native reply. Compare the document without retaining a login URL.
    const [frame] = await chrome.scripting.executeScript({
      target: {tabId: id, documentIds: [documentId]}, func: () => true
    }).catch(() => []);
    return frame?.result === true;
  }
  return !job.documents || tab.url === ENTRY;
}

async function lastNormalTab(id) {
  const windows = (await chrome.windows.getAll({windowTypes: ["normal"], populate: true}))
    .filter((w) => !w.incognito);
  return windows.length === 1 && windows[0].tabs?.length === 1 && windows[0].tabs[0].id === id;
}

async function closeOwned(job, keepLast) {
  // Clean up portal opener pages first, then consider the final query page.
  const ids = [...job.tabs.filter((id) => id !== job.active), job.active];
  for (const id of ids) {
    const keep = keepLast && id === job.active && await lastNormalTab(id).catch(() => false);
    if (!(await canCleanTab(job, id))) continue;
    if (keep) {
      await chrome.tabs.update(id, {url: WAITING}).catch(() => {});
    } else {
      await chrome.tabs.remove(id).catch(() => {});
    }
  }
}

async function clearJob(job, closeTabs, keepLast = false) {
  await chrome.storage.session.remove("job");
  await chrome.alarms.clear(EXPIRY);
  try {
    if (closeTabs) await closeOwned(job, keepLast);
  } finally {
    if (!job.interactive) await guardScheduledTabs([]);
  }
}

async function isStillActive(job) {
  const response = await native({type: "active", token: job.token});
  if (!response?.ok) throw new Error("无法核对桌面查询状态。");
  if (response.active === true) return true;
  // The desktop already cancelled this token. Discard it without posting a
  // result or a failure to the new desktop job.
  await clearJob(job, true);
  return false;
}

async function finish(job, message) {
  let acceptedResult = false;
  try {
    const response = await native({...message, token: job.token});
    if (!response?.ok) throw new Error("桌面程序未接受本次查询结果。");
    acceptedResult = response.ok === true && message.type === "result";
  } finally {
    await clearJob(job, message.type === "result" || !job.interactive, acceptedResult && job.keepEdgeOpen === true);
  }
}

async function discardReservation(id) {
  if (isLauncher(await settledTab(id), "", true)) await chrome.tabs.remove(id).catch(() => {});
}

async function reservationIn(win, url) {
  const id = win?.tabs?.length === 1 ? win.tabs[0].id : undefined;
  if (Number.isInteger(id)) return id;
  // Some builds populate the created window after returning it. Only adopt
  // the local reservation when its tab ID was missing from the create reply.
  const deadline = Date.now() + 1600;
  const query = Number.isInteger(win?.id) ? {windowId: win.id} : {};
  do {
    const tabs = await chrome.tabs.query(query);
    const matches = tabs.filter((t) => t.url === url || t.pendingUrl === url);
    if (matches.length === 1 && Number.isInteger(matches[0].id)) return matches[0].id;
    await delay(50);
  } while (Date.now() < deadline);
}

async function createBackgroundTab(allowWindow) {
  try {
    const windows = (await chrome.windows.getAll({windowTypes: ["normal"]})).filter((w) => !w.incognito);
    const target = windows.find((w) => w.focused) || windows[0];
    if (target) {
      const tab = await chrome.tabs.create({windowId: target.id, url: RESERVED, active: false});
      return {id: tab.id};
    }
    if (!allowWindow || !(await chrome.permissions.contains({permissions: ["background"]}))) return;
    // With desktop Edge, explicitly setting focused:false overrides the
    // minimized show state. A minimized normal window has no activation.
    const url = RESERVED + "#" + crypto.randomUUID();
    const win = await chrome.windows.create({type: "normal", state: "minimized", url});
    const id = await reservationIn(win, url);
    if (id === undefined) return;
    const tab = await settledTab(id);
    const actual = tab && await chrome.windows.get(tab.windowId).catch(() => null);
    if (actual?.state !== "minimized" || actual.focused !== false || !isLauncher(tab, "", true)) {
      await discardReservation(id);
      return;
    }
    return {id, temporaryWindow: true};
  } catch {
    // The user may close Edge while the worker is reserving the page.
    return undefined;
  }
}

async function begin(token, launcherId, allowWindow = false) {
  if (!TOKEN.test(token)) return {ok: false, message: "查询编号无效。"};
  let previous = await readJob();
  if (previous && previous.token !== token && !(await isStillActive(previous))) previous = null;
  if (previous && previous.deadline <= Date.now()) {
    await finish(previous, {type: "error", message: "上次查询已超时。"}).catch(() => {});
  } else if (previous) {
    if (launcherId !== undefined && previous.token === token && !previous.tabs.includes(launcherId) &&
        isLauncher(await getTab(launcherId), token)) {
      await chrome.tabs.remove(launcherId).catch(() => {});
    }
    return {ok: false, message: "已有查询正在进行。"};
  }
  // Only claim a desktop task after the browser has a usable destination.
  const destination = launcherId === undefined ? await createBackgroundTab(allowWindow) : {id: launcherId};
  if (!destination) return {ok: false, message: "没有可用的 Edge 查询窗口。"};
  const {id, temporaryWindow} = destination;
  let reply;
  try {
    reply = await native({type: "claim", token});
    if (!reply?.ok || reply.browser !== "edge") {
      return {ok: false, message: "本次查询已过期或已取消，请在桌面程序中重新查询。"};
    }
  } finally {
    if (launcherId === undefined && (!reply?.ok || reply.browser !== "edge")) {
      await discardReservation(id);
    }
  }
  const job = {
    token, config: reply.config, interactive: !!reply.interactive,
    keepEdgeOpen: !temporaryWindow && reply.keep_edge_open === true && reply.background_query !== true,
    active: id, tabs: [id], documents: {}, phase: "entry", loginClicked: false,
    deadline: Date.now() + (reply.interactive ? 300000 : 150000), hint: "打开校园卡平台"
  };
  if (temporaryWindow && (job.interactive || reply.background_query !== true)) {
    await discardReservation(id);
    await finish(job, {type: "error", message: "后台查询设置已变更。"});
    return {ok: false};
  }
  try {
    await saveJob(job);
    await chrome.alarms.create(EXPIRY, {when: job.deadline});
    if (!job.interactive) await guardScheduledTabs(job.tabs);
    if (!isLauncher(await settledTab(id), token, launcherId === undefined)) {
      throw new Error("查询页面已关闭或离开。");
    }
    await chrome.tabs.update(id, {url: ENTRY});
  } catch {
    await finish(job, {type: "error", message: "Edge 无法打开校园卡平台。"});
  }
  return {ok: true};
}

function onAlarm(alarm) {
  serial(async () => {
    const job = await readJob();
    if (alarm.name === POLL) {
      await schedulePoll();
      if (job && job.deadline > Date.now() && await isStillActive(job)) return;
      const reply = await native({type: "poll"});
      if (reply?.ok && TOKEN.test(reply.token)) await begin(reply.token, undefined, reply.background_query === true);
    } else if (alarm.name === EXPIRY && job && job.deadline <= Date.now()) {
      await finish(job, {type: "error", message: "查询超时，当前步骤：" + job.hint + "。请在设置中手动重试。"});
    }
  }).catch(() => {});
}

function onTabClosed(id) {
  serial(async () => {
    const job = await readJob();
    if (job?.active === id) await finish(job, {type: "error", message: "查询页面已关闭。"});
  }).catch(() => {});
}

function onTabUpdated(id, change, tab) {
  if (change.status !== "complete" || !isExpiryPage(tab.url)) return;
  serial(async () => {
    const job = await readJob();
    if (job && !job.interactive && job.active === id) await expiredLogin(job);
  }).catch(() => {});
}

async function handle(message, sender) {
  if (!sender.tab || sender.frameId !== 0) return {ok: false};
  const id = sender.tab.id;
  if (message.type === "launch" &&
      (sender.url === LAUNCH || sender.url === LAUNCH + "#" + message.token)) {
    return begin(message.token, id);
  }
  const origin = new URL(sender.url).origin;
  if (origin !== SCHOOL && origin !== SSO) return {ok: false};
  const job = await readJob();
  if (!job || Date.now() > job.deadline) return {ok: false};
  if (id !== job.active) {
    // Some portal versions open the next page with target="_blank".
    if (message.type !== "context" || origin !== SCHOOL ||
        sender.tab.openerTabId !== job.active || !(Date.now() < job.expectChildUntil)) return {ok: false};
    job.active = id;
    job.tabs.push(id);
    if (!job.interactive) await guardScheduledTabs(job.tabs);
    delete job.expectChildUntil;
    await saveJob(job);
  }
  if (message.type === "context") {
    if (origin === SSO && !job.interactive) {
      await expiredLogin(job);
      return {ok: false};
    }
    if (sender.documentId) {
      (job.documents ||= {})[id] = sender.documentId;
      await saveJob(job);
    }
    return {ok: true, config: job.config, phase: job.phase, loginClicked: job.loginClicked};
  }
  if (job.documents?.[id] && sender.documentId && job.documents[id] !== sender.documentId) {
    return {ok: false};
  }
  if (message.type === "error") {
    await finish(job, {type: "error", message: String(message.message).slice(0, 200)});
    return {ok: true};
  }
  // Only check when an actual page action is about to occur. Native result
  // delivery performs its own atomic token check. No heartbeat process runs.
  if ((message.type === "login" || message.type === "phase") && !(await isStillActive(job))) {
    return {ok: false};
  }
  if (message.type === "login" && origin === SSO && !job.loginClicked) {
    job.loginClicked = true;
    job.hint = "等待 Edge 确认通行密钥";
  } else if (message.type === "phase" && origin === SCHOOL &&
             ({entry: "type", type: "form", form: "read"})[job.phase] === message.phase) {
    job.phase = message.phase;
    job.hint = {type: "选择用电缴费", form: "选择宿舍", read: "读取剩余电量"}[job.phase];
    if (job.phase !== "read") job.expectChildUntil = Date.now() + 12000;
    if (job.phase === "form") {
      // The notice may be a DOM dialog or a native JS dialog on the next page.
      // Arm the native handler only around the electricity-type click.
      await chrome.scripting.executeScript({
        target: {tabId: id, allFrames: true}, world: "MAIN",
        func: () => {
          if (location.origin === "https://epay.ecnu.edu.cn") {
            sessionStorage.setItem("ecnu-dorm-notice-until", String(Date.now() + 12000));
          }
        }
      }).catch(() => {});
      await chrome.scripting.executeScript({
        target: {tabId: id, allFrames: true}, world: "MAIN", files: ["notice.js"]
      }).catch(() => {});
    }
  } else if (message.type === "result" && origin === SCHOOL && job.phase === "read" &&
             /^-?\d{1,10}(?:\.\d{1,8})?$/.test(message.value)) {
    await finish(job, {type: "result", value: message.value});
    return {ok: true};
  } else {
    return {ok: false};
  }
  await saveJob(job);
  return {ok: true};
}

function receive(message, sender, respond) {
  serial(() => handle(message, sender)).then(respond, () => {
    respond({ok: false, message: "无法与桌面程序通信，请检查 Edge 扩展连接。"});
  });
  return true;
}

if (isMicrosoftEdge()) {
  chrome.runtime.onInstalled.addListener(register);
  chrome.runtime.onStartup.addListener(register);
  chrome.alarms.onAlarm.addListener(onAlarm);
  chrome.tabs.onRemoved.addListener(onTabClosed);
  chrome.tabs.onUpdated.addListener(onTabUpdated);
  chrome.runtime.onMessage.addListener(receive);
}
