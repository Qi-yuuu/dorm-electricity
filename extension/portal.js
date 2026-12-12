// Both browser hosts use these exact controls and phase transitions.
async function runCampusPortal(send) {
  "use strict";
  if (window !== window.top ||
      !["https://epay.ecnu.edu.cn", "https://sso.ecnu.edu.cn"].includes(location.origin)) return;
  const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const compact = (value) => String(value ?? "").normalize("NFKC").replace(/\s/g, "");
  const fields = ["缴费区域", "缴费楼栋", "缴费楼层", "缴费房间"];
  const selectIds = ["elcdistrict", "elcbuis", "elcfloor", "elcroom"];
  const widgets = ".el-select,.ant-select,.layui-form-select,.select2-container,span.combo,[role=combobox]";
  const controls = "select," + widgets;
  const optionSelector = "[role=option],.ant-select-item-option,.el-select-dropdown__item,.layui-form-select dd,.select2-results__option,.combobox-item";
  const nameNodes = "button,a,input[type=button],input[type=submit],input[type=image],img[alt],span,div,li,p,label,td,th,dt,dd,b,strong,h3,h4";
  const normName = (value) => compact(value).replace(/^[*]+|[：:*]+$/g, "");
  const shown = (el) => !!el?.getClientRects().length &&
    !el.closest("[hidden],[aria-hidden=true]") &&
    el.ownerDocument.defaultView.getComputedStyle(el).visibility !== "hidden";
  function textOf(el) {
    if (el.tagName === "INPUT") return el.value;
    if (el.tagName === "IMG") return el.alt;
    if (el.tagName === "LABEL" && el.control) {
      const copy = el.cloneNode(true);
      copy.querySelectorAll("select,input,textarea,button,output").forEach((node) => node.remove());
      return copy.textContent;
    }
    return el.innerText ?? el.textContent;
  }

  function documents(root = document) {
    const result = [root];
    for (const frame of root.querySelectorAll("iframe,frame")) {
      try {
        if (shown(frame) && frame.contentDocument?.body &&
            frame.contentWindow.location.origin === location.origin) {
          result.push(...documents(frame.contentDocument));
        }
      } catch { /* Frames on other origins do not participate in this form. */ }
    }
    return result;
  }

  function named(root, label, selector = nameNodes) {
    return [...root.querySelectorAll(selector)].filter((el) =>
      shown(el) && normName(textOf(el)) === label);
  }

  function exactAction(label, roots = documents()) {
    for (const doc of roots) {
      const matches = named(doc, label);
      const leaf = matches.find((el) => !matches.some((other) => other !== el && el.contains(other)));
      if (leaf) return leaf.closest("button,a,[role=button],[onclick],li") || leaf;
    }
    return null;
  }

  async function wait(get, label, timeout = 18000) {
    const until = Date.now() + timeout;
    do {
      const value = get();
      if (value) return value;
      await pause(180);
    } while (Date.now() < until);
    throw new Error("未能" + label + "，请检查浏览器中的学校页面后重试。");
  }

  async function advance(phase) {
    if (!(await send({type: "phase", phase}))?.ok) throw new Error("本次查询已结束。");
  }

  const passkeyTab = () => named(document, "通行密钥", "[role=tab]")[0];

  function passkeyControls(tab) {
    if (tab?.getAttribute("aria-selected") !== "true") return null;
    const forms = [...document.querySelectorAll("form#webauthnLoginForm")].filter(shown);
    if (forms.length !== 1) return null;
    const form = forms[0];
    const input = form.querySelector("input[name=username]");
    const button = form.querySelector("button#webauthSubmitBtn");
    return shown(input) && shown(button) && input.form === form && button.form === form
      ? {tab, form, input, button} : null;
  }

  function sameControls(a, b) {
    return !!a && !!b && a.tab === b.tab && a.form === b.form &&
      a.input === b.input && a.button === b.button;
  }

  function passkeyBusy(current) {
    return current.button.classList.contains("ant-btn-loading") ||
      current.button.getAttribute("aria-busy") === "true" || current.form.getAttribute("aria-busy") === "true";
  }

  async function stablePasskeyForm(id, userClick) {
    let previous, stableSince = 0, nextTabClick = 0;
    return wait(() => {
      if (userClick.submitted) return userClick.submitted;
      const tab = passkeyTab();
      const current = passkeyControls(tab);
      if (!current) {
        previous = null;
        if (tab && tab.getAttribute("aria-selected") !== "true" && Date.now() >= nextTabClick) {
          tab.click();
          nextTabClick = Date.now() + 1000;
        }
        return null;
      }
      if (passkeyBusy(current)) {
        userClick.submitted = current;
        return current;
      }
      if (current.input.value !== id) {
        previous = null;
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
        setter.call(current.input, id);
        current.input.dispatchEvent(new Event("input", {bubbles: true}));
        current.input.dispatchEvent(new Event("change", {bubbles: true}));
        return null;
      }
      if (current.button.disabled || current.button.classList.contains("disabled") ||
          current.button.getAttribute("aria-disabled") === "true") {
        previous = null;
        return null;
      }
      if (!sameControls(previous, current)) {
        previous = current;
        stableSince = Date.now();
      }
      return Date.now() - stableSince >= 700 ? current : null;
    }, "稳定选中学校的通行密钥表单");
  }

  async function watchPasskeyLogin(original) {
    let leaving = false, replacedSince = 0;
    const onHide = () => { leaving = true; };
    window.addEventListener("pagehide", onHide);
    try {
      const deadline = Date.now() + 300000;
      while (!leaving && Date.now() < deadline) {
        const tab = passkeyTab();
        const component = original?.form.closest("app-login-by-webauthn") ||
          original?.form.parentElement || document.querySelector("app-login-by-webauthn");
        const notices = component?.querySelectorAll(".normal-toast .ant-alert-message,.normal-toast [role=alert]") || [];
        if ([...notices].some((el) => shown(el) && el.textContent.trim())) {
          throw new Error("学校提示通行密钥验证未完成。请查看浏览器中的登录提示，再点击“立即查询”。");
        }
        // Redirects can render or unload transient pages. Only fail when a
        // usable login screen persists after replacing the submitted form.
        const replaced = tab && (!original || !original.form.isConnected);
        if (replaced) {
          if (!replacedSince) replacedSince = Date.now();
          if (Date.now() - replacedSince >= 3500) {
            throw new Error("通行密钥提交后，学校的登录表单已切换。请查看浏览器中的提示，再点击“立即查询”。");
          }
        } else {
          replacedSince = 0;
        }
        await pause(300);
      }
    } finally {
      window.removeEventListener("pagehide", onHide);
    }
  }

  async function login(job) {
    if (job.loginClicked) {
      await watchPasskeyLogin(null);
      return;
    }
    const id = String(job.config.student_id);
    const userClick = {submitted: null};
    const noteUserClick = (event) => {
      if (!event.isTrusted) return;
      const current = passkeyControls(passkeyTab());
      if (current && current.button.contains(event.target) && current.input.value) userClick.submitted = current;
    };
    let current;
    document.addEventListener("click", noteUserClick, true);
    try {
      await wait(passkeyTab, "找到通行密钥登录标签");
      // The school restores its preferred method twice after mount. An early
      // click can leave Chrome awaiting a passkey for a detached form.
      await pause(1500);
      await stablePasskeyForm(id, userClick);
      if (!(await send({type: "login"}))?.ok) return;
      // Reacquire after the native handshake: the form or restored username
      // may have changed. An in-flight manual login already owns this attempt.
      current = await stablePasskeyForm(id, userClick);
      if (!userClick.submitted && !passkeyBusy(current)) current.button.click();
    } finally {
      document.removeEventListener("click", noteUserClick, true);
    }
    await watchPasskeyLogin(current);
  }

  function valueMatches(text, index, value) {
    const actual = compact(text);
    const wanted = compact(value);
    if (actual === wanted) return true;
    if (index < 2) return false;
    if (index === 2) {
      const floor = actual.match(/^第?0*(\d+)(?:楼|层|楼层|F)?$/i);
      return !!floor && Number(floor[1]) === Number(wanted);
    }
    return actual.replace(/(?:房间|室|房)$/, "") === wanted;
  }

  function field(index) {
    const label = fields[index];
    for (const doc of documents()) {
      const campusSelect = doc.querySelector("select#" + selectIds[index]);
      if (shown(campusSelect)) return campusSelect;
      const labels = named(doc, label);
      for (const marker of labels.reverse()) {
        const target = marker.tagName === "LABEL" ? marker.control : null;
        if (target?.matches(controls)) return target;
        for (let row = marker.parentElement; row && row !== doc.body; row = row.parentElement) {
          if (fields.some((other) => other !== label && compact(row.innerText).includes(other))) break;
          const select = row.querySelector("select");
          if (select) return select;
          const widget = [...row.querySelectorAll(widgets)].find(shown);
          if (widget) return widget;
        }
      }
      // Some tables pair all four headings with four controls in a separate
      // row. Allow positional mapping only when all four headings and selects
      // are present, uniquely and in the documented order.
      const selects = [...doc.querySelectorAll("select")].filter(shown);
      const headings = fields.map((name) => named(doc, name, "label,td,th,dt,span")[0]);
      if (selects.length === 4 && headings.every(Boolean) &&
          headings.slice(1).every((el, i) => headings[i].compareDocumentPosition(el) & 4)) {
        return selects[index];
      }
    }
    return null;
  }

  const placeholder = (label) =>
    /^(?:请选择.*|[-—]+|选择(?:缴费)?(?:区域|楼栋|楼层|房间)|正在加载.*|加载中.*|暂无数据)$/.test(compact(label));
  const optionLabel = (option) => option.label.trim();
  function availableOptions(control) {
    return [...control.options].filter((o) => !o.matches(":disabled") &&
      !o.closest("[hidden],[aria-hidden=true],[aria-disabled=true]") &&
      o.value !== "" && optionLabel(o) && !placeholder(optionLabel(o)));
  }

  function matchingOption(control, index, value, exact) {
    const choices = availableOptions(control);
    let matches = choices.filter((o) => optionLabel(o) === value);
    // Old settings can contain a bare number where the school writes "4楼".
    if (!exact && !matches.length && /^\d+$/.test(value) && index >= 2) {
      matches = choices.filter((o) => valueMatches(optionLabel(o), index, value));
    }
    if (matches.length > 1) throw new Error("学校页面有重名选项，请核对后重试。");
    return matches[0];
  }

  // An old floor/room can have exactly the same label as a new one. Require
  // actual replacement of its select or option data after changing an ancestor.
  const stale = new WeakSet();
  function expectRefresh(index) {
    for (let child = index + 1; child < fields.length; child++) {
      const el = field(child);
      if (el?.tagName !== "SELECT" || !availableOptions(el).length || stale.has(el)) continue;
      stale.add(el);
      const observer = new MutationObserver(() => {
        stale.delete(el);
        observer.disconnect();
      });
      observer.observe(el, {childList: true, subtree: true, characterData: true,
                            attributes: true, attributeFilter: ["value", "label"]});
    }
  }

  // Selecting e.g. a district can start a second load for its default
  // building. Do not race that load with a change to another building.
  function loadingDefaults(control, index) {
    for (let i = index + 1; i < fields.length; i++) {
      if (control?.tagName !== "SELECT" || !availableOptions(control).includes(control.selectedOptions[0])) break;
      control = field(i);
      if (stale.has(control)) return true;
    }
    return false;
  }

  function ready(control) {
    return control && !stale.has(control) && !control.matches(":disabled") &&
      control.getAttribute("aria-disabled") !== "true" && control.getAttribute("aria-busy") !== "true";
  }

  // A second response can replace IDs without changing the visible labels.
  // Restart the quiet period on a new control, new data or a loading state.
  const settleMs = 650;
  function stabilityCheck() {
    let previous, snapshot, since;
    return (control, data) => {
      if (!control || control !== previous || data !== snapshot) {
        previous = control;
        snapshot = data;
        since = performance.now();
        return false;
      }
      return performance.now() - since >= settleMs;
    };
  }

  function optionSnapshot(control, choices = availableOptions(control)) {
    return JSON.stringify([control.selectedIndex, choices.map(o => [optionLabel(o), o.value])]);
  }

  function selected(control, index, value, exact = false) {
    if (control.tagName === "SELECT") {
      const opt = matchingOption(control, index, value, exact);
      return !!opt && control.selectedOptions[0] === opt;
    }
    const parts = [control, ...control.querySelectorAll("input,.ant-select-selection-item,.select2-selection__rendered,.el-input__inner,.combo-text")];
    return parts.some((el) => [el.value, el.title, el.innerText].some((v) => v != null && valueMatches(v, index, value)));
  }

  let noticeAccepted = false;
  function acknowledgeNotice() {
    if (noticeAccepted) return;
    for (const doc of documents()) {
      for (const dialog of doc.querySelectorAll('[role=alertdialog],[role=dialog],dialog[open],.modal,.layui-layer,.messager-window,.dialog,.ui-dialog,.el-message-box,.ant-modal,.sweet-alert,.swal2-popup,.jbox')) {
        if (!shown(dialog)) continue;
        const body = compact(dialog.innerText);
        if (/确认(?:缴费|支付|付款|充值|购电)|是否.*(?:支付|付款|充值|缴费)|扣款|提交订单|支付金额|充值金额|缴费金额|[0-9.]+\s*元/.test(body)) continue;
        const button = named(dialog, "确定").at(-1);
        if (button) {
          noticeAccepted = true;
          (button.closest("button,a,[role=button]") || button).click();
          return;
        }
      }
    }
  }

  async function choose(index, value, exact = false) {
    const stable = stabilityCheck();
    let opened = false;
    let clicked = false;
    await wait(() => {
      if (!exact) acknowledgeNotice();
      const control = field(index);
      if (!ready(control) || (exact && control.tagName !== "SELECT")) return stable(null);
      if (selected(control, index, value, exact)) return true;
      if (clicked) return false;
      if (control.tagName === "SELECT") {
        const option = matchingOption(control, index, value, exact);
        if (!option || loadingDefaults(control, index)) return stable(null);
        if (!stable(control, optionSnapshot(control))) return false;
        expectRefresh(index);
        control.selectedIndex = option.index;
        for (const name of ["input", "change"]) {
          control.dispatchEvent(new control.ownerDocument.defaultView.Event(name, {bubbles: true}));
        }
        clicked = true;
      } else {
        if (!opened) {
          control.click();
          opened = true;
        }
        const options = [...control.ownerDocument.querySelectorAll(optionSelector)].filter((o) =>
          shown(o) && o.getAttribute("aria-disabled") !== "true" && valueMatches(o.innerText, index, value));
        if (options.length !== 1) return stable(null);
        if (!stable(options[0], options[0].getAttribute("data-value"))) return false;
        options[0].click();
        clicked = true;
      }
      return false;
    }, "选择" + fields[index] + "“" + value + "”");
  }

  function checkPath(path, doc, exact = false) {
    const ids = path.map((value, index) => {
      const el = field(index);
      if (!ready(el) || el.ownerDocument !== doc || (exact && el.tagName !== "SELECT") ||
          !selected(el, index, value, exact)) {
        throw new Error("网页中的宿舍选择发生变化，请重试。");
      }
      return el.tagName === "SELECT" ? el.value : null;
    });
    return JSON.stringify(ids);
  }

  const validLabel = (s) => typeof s === "string" && s.length > 0 && s.length <= 80 &&
    s.trim() === s && !/[\u0000-\u001f\u007f-\u009f]/.test(s) && !placeholder(s);

  async function listDorms() {
    let path = [];
    while (true) {
      for (let i = 0; i < path.length; i++) await choose(i, path[i], true);
      const stable = stabilityCheck();
      const options = await wait(() => {
        const el = field(path.length);
        if (!ready(el) || el.tagName !== "SELECT" || !shown(el)) {
          return stable(null);
        }
        const choices = availableOptions(el);
        if (!choices.length) return stable(null);
        if (!stable(el, optionSnapshot(el, choices))) return;
        const labels = choices.map(optionLabel);
        checkPath(path, el.ownerDocument, true);
        if (labels.length > 256 || !labels.every(validLabel) || new Set(labels).size !== labels.length) {
          throw new Error("学校页面的寝室选项重复或格式异常，请核对后重试。");
        }
        return labels;
      }, "读取" + fields[path.length] + "选项");
      const reply = await send({type: "options", path, options});
      if (!reply?.ok) return;
      path = reply.path;
      if (!Array.isArray(path) || !path.length || path.length > 3 || !path.every(validLabel)) {
        throw new Error("寝室选择无效，请重新加载。");
      }
    }
  }

  function parseNumber(text) {
    const match = compact(text).replace(/−/g, "-").match(/^(-?\d{1,10}(?:\.\d{1,8})?)(?:度|千瓦·?时|kW[·.]?h)?$/i);
    return match?.[1] ?? null;
  }

  function reading() {
    const labelPattern = /^剩余电量(?:\((?:度|kWh|千瓦时)\))?[:：]?$/i;
    for (const doc of documents()) {
      for (const label of doc.querySelectorAll("label,span,div,p,td,th,dt,b,strong")) {
        if (!shown(label)) continue;
        const text = compact(textOf(label));
        const direct = /^剩余电量(?:\((?:度|kWh|千瓦时)\))?[:：]?(.*)$/i.exec(text);
        if (direct && parseNumber(direct[1]) !== null) return {element: label, value: parseNumber(direct[1])};
        if (!labelPattern.test(text)) continue;
        const target = label.tagName === "LABEL" ? label.control : null;
        const next = label.nextElementSibling;
        const candidates = [target, next?.querySelector("input,output"), next];
        for (let p = label.parentElement, i = 0; p && i < 3; p = p.parentElement, i++) {
          const rowText = compact(p.innerText);
          if (!rowText.startsWith(text) || /缴费区域|缴费房间|金额|账户余额/.test(rowText)) break;
          const inputs = p.querySelectorAll("input:not([type=hidden]),output");
          if (inputs.length === 1) candidates.push(inputs[0]);
          const sibling = p.nextElementSibling;
          if (p.tagName === "TD" || p.tagName === "TH") candidates.push(sibling?.querySelector("input,output"), sibling);
        }
        for (const el of candidates.filter(Boolean)) {
          if (!shown(el)) continue;
          const value = parseNumber(el.value ?? el.innerText);
          if (value !== null) return {element: el, value};
        }
      }
    }
    return null;
  }

  async function enterForm(config) {
    const values = [config.area, config.building, config.floor, config.room];
    for (let i = 0; i < fields.length; i++) await choose(i, values[i]);
    const doc = field(0)?.ownerDocument;
    checkPath(values, doc);
    const query = () => {
      const button = doc.getElementById("queryBill");
      if (!button) return exactAction("查询", [doc]);
      return shown(button) && ready(button) && normName(textOf(button)) === "查询" ? button : null;
    };
    const stable = stabilityCheck();
    const {button, selection} = await wait(() => {
      const button = query();
      if (!ready(button)) return stable(null);
      const selection = checkPath(values, doc);
      if (stable(button, selection)) return {button, selection};
    }, "确认寝室选项和查询按钮已就绪");
    const before = reading();
    let changed = false;
    const observer = before && new MutationObserver(() => { changed = true; });
    observer?.observe(before.element, {characterData: true, childList: true, subtree: true, attributes: true, attributeFilter: ["value"]});
    try {
      await advance("read");
      if (checkPath(values, doc) !== selection || query() !== button || !ready(button)) {
        throw new Error("页面已更新，请重新查询。");
      }
      button.click();
      const result = await wait(() => {
        const next = reading();
        if (!next) { changed = true; return null; }
        if (!before || changed || next.value !== before.value || next.element !== before.element) return next;
        return null;
      }, "读取本次查询返回的剩余电量", 25000);
      // Dropdowns may still be present in a single-page portal. Never report
      // the returned number if the selection changed during the request.
      const ids = JSON.parse(selection);
      if (values.some((v, i) => {
        const el = field(i);
        return el && (!selected(el, i, v) || (ids[i] !== null && el.value !== ids[i]));
      })) {
        throw new Error("查询期间房间发生变化，请重新查询。");
      }
      await send({type: "result", value: result.value});
    } finally {
      observer?.disconnect();
    }
  }

  async function run() {
    const job = await send({type: "context"});
    if (!job?.ok) return;
    if (job.catalog === true && (job.interactive !== true || location.origin !== "https://epay.ecnu.edu.cn" ||
                                !["entry", "type", "form"].includes(job.phase))) return;
    if (location.origin === "https://sso.ecnu.edu.cn") {
      if (job.interactive === false) {
        await send({type: "login_required"});
        return;
      }
      await login(job);
      return;
    }
    let phase = job.phase;
    for (const [start, next, caption] of [["entry", "type", "水电缴费"], ["type", "form", "用电缴费"]]) {
      if (phase !== start) continue;
      const entry = await wait(() => exactAction(caption), "找到“" + caption + "”");
      await advance(next);
      entry.click();
      phase = next;
    }
    if (job.catalog === true) {
      if (phase === "form") await listDorms();
      return;
    }
    if (phase === "form") await enterForm(job.config);
    else if (phase === "read") {
      // Reached only on a fresh document, following a form navigation.
      const result = await wait(reading, "读取结果页的剩余电量", 25000);
      await send({type: "result", value: result.value});
    }
  }

  await run().catch((error) => send({type: "error", message: error.message}).catch(() => {}));
}
