"use strict";

/*
 * Trusted host-side management for opt-in B1 connections.  This module is
 * only mounted after the local console session has been authenticated and
 * the server reports that connection management is enabled.  It never lets
 * the browser choose an identity, backend, project scope or role.
 */

const MC_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
const MC_DEVICE_STATUS = {
  active: "登记有效", expired: "登记已过期", revoked: "已移除", not_yet_valid: "尚未生效",
};
const MC_PRESENCE = {online: "在线", offline: "离线", unknown: "在线状态未知"};
const MC_APP_STATUS = {
  active: "有效", pending: "待审批", approved: "已批准 · 待领取", revoked: "已撤销",
  expired: "已过期", target_changed: "目标已更换", inactive: "不可用",
};
const MC_EVENT_LABELS = {
  "bootstrap.call": "应用读取", "bootstrap.trial": "可信端试读",
  "grant.requested": "应用申请读取", "grant.approved": "已批准授权", "grant.denied": "已拒绝申请",
  "grant.cancelled": "申请已取消", "grant.expired": "申请或授权已过期", "grant.issued": "应用已领取授权",
  "grant.revoked": "已撤销应用授权", "grant.replaced": "旧应用授权已替换",
  "grant.request_invalidated": "待审申请已失效", "device.revoked": "已移除设备登记",
};
const MC_RESULT_LABELS = {
  ready: "完整", partial: "部分可用", empty: "未选择条目", unavailable: "不可用",
  ok: "完成", approved: "已批准", denied: "已拒绝", revoked: "已撤销", replaced: "已替换",
  expired: "已过期", device_revoked: "设备已移除", client: "客户端取消", superseded: "已重新申请",
};
const MC_COVERAGE_LABELS = {
  review_required: "部分条目需重新核对，已暂停发送",
  budget: "超出本次输出预算，部分条目已跳过",
  verification_incomplete: "部分原文暂未完成核验，已暂停发送",
};
const MC_GRANT_REASON_LABELS = {
  revoked: "该授权已撤销，可读内容已清空。",
  expired: "该授权已过期，可读内容已清空。",
  target_changed: "设备与记忆目标的绑定已变化，需要重新核对。",
  manifest_changed: "可分享清单已变化，需要重新审批后才能查看。",
  item_removed: "部分已授权条目已失效，旧内容不再展示。",
};
const MC_METHOD_LABELS = {"https-direct": "HTTPS 直连"};

function mcBlankState() {
  return {
    mounted: false, mountId: 0, loadSerial: 0, lookupSerial: 0, detailSerial: 0,
    dialogSerial: 0, previewSerial: 0, trialSerial: 0, confirmSerial: 0,
    nodes: null, host: null, devices: [], nextCursor: null, pairings: [], grants: [],
    events: [], eventsTruncated: false, lookup: null, lookupBusy: false, lookupNodes: null,
    dialogKind: "", grantEditor: null, confirmBusy: false, confirmAction: null,
    opener: null, grantLabels: new Map(), eventsSerial: 0, devicesSerial: 0,
  };
}

let mcState = mcBlankState();

function mcMake(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== "") node.textContent = text;
  return node;
}

function mcAction(label, className, handler) {
  const node = mcMake("button", className, label);
  node.type = "button";
  node.onclick = handler;
  return node;
}

function mcWithIcon(node, name, size = 16) {
  if (typeof icon === "function") node.prepend(icon(name, size));
  return node;
}

function mcNormalizeCode(value) {
  const raw = String(value || "").toUpperCase().replace(/[\s-]/g, "");
  if (raw.length !== 8 || [...raw].some(ch => !MC_CODE_ALPHABET.includes(ch))) return "";
  return raw;
}

function mcDisplayCode(raw) {
  return raw.slice(0, 4) + "-" + raw.slice(4);
}

function mcOperationId() {
  const bytes = new Uint8Array(16);
  if (window.crypto && typeof window.crypto.getRandomValues === "function") {
    window.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  return "ui_" + Array.from(bytes, value => value.toString(16).padStart(2, "0")).join("");
}

function mcTimeNode(value, fallback = "时间未知") {
  const node = mcMake("time");
  const parsed = typeof value === "string" ? new Date(value) : new Date(NaN);
  if (!value || Number.isNaN(parsed.getTime())) {
    node.textContent = fallback;
    return node;
  }
  node.dateTime = value;
  try {
    node.textContent = new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit",
      hour12: false, timeZoneName: "short",
    }).format(parsed);
  } catch {
    node.textContent = parsed.toISOString().replace(".000Z", "Z");
  }
  return node;
}

function mcMetaLine(label, value, valueIsTime = false) {
  const row = mcMake("div", "mc-meta-line");
  row.append(mcMake("span", "mc-meta-label", label));
  if (valueIsTime) row.append(mcTimeNode(value));
  else row.append(mcMake("span", "mc-meta-value", value == null ? "未知" : String(value)));
  return row;
}

function mcTag(text, extra = "") {
  return mcMake("span", "tag mc-tag" + (extra ? " " + extra : ""), text);
}

function mcEmptyNote(text) {
  return mcMake("p", "note mc-empty", text);
}

function mcSafeError(error, fallback = "操作未完成，请稍后重试。") {
  const text = error && typeof error.message === "string" ? error.message.trim() : "";
  return text && text.length <= 240 ? text : fallback;
}

function mcShowToast(text) {
  if (typeof toast === "function") toast(text);
}

function mcCanWrite() {
  return !!(state.session && !state.session.readonly && state.session.connect && state.session.connect.writable === true);
}

function mcResetDialogState() {
  mcState.dialogSerial++;
  mcState.previewSerial++;
  mcState.trialSerial++;
  mcState.dialogKind = "";
  mcState.grantEditor = null;
}

function mcCloseDialog(dialog) {
  if (dialog && dialog.open) dialog.close();
}

function mcInitDialogs() {
  const main = document.getElementById("connectDialog");
  const confirm = document.getElementById("connectConfirm");
  if (main) {
    main.addEventListener("close", () => {
      mcResetDialogState();
      main.replaceChildren();
      const opener = mcState.opener;
      mcState.opener = null;
      if (opener && typeof opener.focus === "function" && opener.isConnected) {
        opener.focus({preventScroll: true});
      }
    });
  }
  if (confirm) {
    confirm.addEventListener("close", () => {
      mcState.confirmSerial++;
      mcState.confirmBusy = false;
      mcState.confirmAction = null;
      confirm.replaceChildren();
    });
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", mcInitDialogs, {once: true});
} else {
  mcInitDialogs();
}

function stopMemoryConnect() {
  mcState.mountId++;
  mcState.loadSerial++;
  mcState.lookupSerial++;
  mcState.detailSerial++;
  mcState.eventsSerial++;
  mcState.devicesSerial++;
  const main = document.getElementById("connectDialog");
  const confirm = document.getElementById("connectConfirm");
  mcCloseDialog(main);
  mcCloseDialog(confirm);
  if (main) main.replaceChildren();
  if (confirm) confirm.replaceChildren();
  const mountId = mcState.mountId;
  mcState = mcBlankState();
  mcState.mountId = mountId;
}

function mcSection(title, description) {
  const section = mcMake("section", "mc-section");
  const head = mcMake("div", "mc-section-head");
  head.append(mcMake("h3", "", title), mcMake("p", "note", description));
  const body = mcMake("div", "mc-section-body");
  section.append(head, body);
  return {section, body};
}

function mcBuildShell(work) {
  const panel = mcMake("section", "panel mc-panel");
  panel.setAttribute("aria-labelledby", "mcHeading");
  const heading = mcMake("div", "mc-heading");
  const titleBox = mcMake("div", "mc-title-box");
  const title = mcMake("h2", "", "新设备与访问");
  title.id = "mcHeading";
  const source = state.session.local ? "SQLite" : "WeKnora";
  const sourceText = state.session.local
    ? "SQLite · 本机只读快照。批准前核对真实条目，不修改原库。"
    : "WeKnora · 主知识库原始 Markdown。批准前逐项回源核验，索引片段不作为原文。";
  titleBox.append(title, mcMake("p", "note", sourceText));
  const refresh = mcWithIcon(mcAction("刷新", "outline mc-refresh", () => mcLoadAll()), "refresh", 15);
  refresh.setAttribute("aria-label", "刷新设备与访问");
  heading.append(titleBox, mcTag(source), refresh);

  const policy = mcMake("div", "mc-policy note");
  policy.textContent = "设备登记与读取授权分开。新电脑登记后仍是零读取权限；每个应用须单独申请，只读所选原文。此页只做主机侧核对、批准与撤销，不创建或切换本机库，也不启动采集。";
  if (state.session.readonly) {
    const readonly = mcMake("p", "note warn mc-readonly", "当前为只读模式：可以查看、核对和试读，不能批准、拒绝或撤销。切换到可写模式后才能变更访问权限。");
    policy.append(readonly);
  }

  const hostBox = mcMake("div", "mc-host-box");
  const status = mcMake("p", "note mc-status");
  status.setAttribute("role", "status");

  const pairings = mcSection("设备登记", "新电脑先核对短码完成登记；登记本身不会授予记忆读取权。");
  const pairList = mcMake("div", "mc-list");
  const codeForm = mcMake("form", "mc-code-form");
  const codeLabel = mcMake("label", "mc-code-label", "输入新电脑上显示的 8 位短码");
  const codeInput = mcMake("input", "mc-code-input");
  codeInput.type = "text";
  codeInput.id = "mcPairCode";
  codeInput.maxLength = 12;
  codeInput.autocomplete = "off";
  codeInput.spellcheck = false;
  codeInput.placeholder = "XXXX-XXXX";
  codeInput.setAttribute("autocapitalize", "characters");
  codeInput.setAttribute("aria-describedby", "mcCodeHint mcCodeStatus");
  codeLabel.append(codeInput);
  const codeButton = mcMake("button", "primary mc-code-submit", "核对该短码");
  codeButton.type = "submit";
  const codeHint = mcMake("p", "note mc-code-hint", "短码只用于人工核对，不能代替审批。安全起见，本页不会从请求列表中显示或自动填入短码。");
  codeHint.id = "mcCodeHint";
  const codeStatus = mcMake("p", "warn mc-code-status");
  codeStatus.id = "mcCodeStatus";
  codeStatus.setAttribute("role", "alert");
  const lookupOut = mcMake("div", "mc-lookup-out");
  codeForm.append(codeLabel, codeButton, codeHint, codeStatus);
  pairings.body.append(pairList, codeForm, lookupOut);

  const grants = mcSection("应用读取申请", "待审批申请需逐句核对并选择 1 或 24 小时期限；已批准但尚未领取的申请单独标示。");
  const grantList = mcMake("div", "mc-list");
  grants.body.append(grantList);

  const devices = mcSection("设备与访问", "离线设备仍保留登记状态，也可以撤销；每个应用的有效授权和绝对到期时间分开显示。");
  const deviceList = mcMake("div", "mc-list");
  const deviceMore = mcMake("div", "mc-more-wrap");
  devices.body.append(deviceList, deviceMore);

  const events = mcSection("最近应用请求与试读", "应用实际读取请求与可信端试读分别记录；试读不计入应用请求，也不代表模型已采用偏好。");
  const eventList = mcMake("div", "mc-event-groups");
  events.body.append(eventList);

  const columns = mcMake("div", "mc-columns");
  const left = mcMake("div", "mc-column");
  const right = mcMake("div", "mc-column");
  left.append(pairings.section, grants.section);
  right.append(devices.section, events.section);
  columns.append(left, right);
  panel.append(heading, policy, hostBox, status, columns);
  work.prepend(panel);

  const nodes = {
    panel, hostBox, status, pairList, codeForm, codeInput, codeButton, codeStatus, lookupOut,
    grantList, deviceList, deviceMore, eventList,
  };
  codeInput.addEventListener("input", () => {
    if (mcState.lookup) {
      const normalized = mcNormalizeCode(codeInput.value);
      if (!normalized || normalized !== mcState.lookup.code) mcClearLookup({message: ""});
    }
    codeStatus.textContent = "";
  });
  codeForm.onsubmit = event => {
    event.preventDefault();
    mcLookupPairing();
  };
  return nodes;
}

function memoryConnectMount(work, _requestId) {
  stopMemoryConnect();
  if (!state.session || !state.session.connect || state.session.connect.enabled !== true) return;
  mcState.mounted = true;
  mcState.mountId++;
  mcState.nodes = mcBuildShell(work);
  mcLoadAll();
}

async function mcFetchAllEvents() {
  const events = [];
  let cursor = null;
  let pages = 0;
  do {
    const args = {limit: 200};
    if (cursor) args.cursor = cursor;
    const data = await api("connect_events", args);
    if (!data || !Array.isArray(data.events)) throw Error("读取请求记录失败。");
    events.push(...data.events);
    cursor = data.next_cursor || null;
    pages++;
  } while (cursor && pages < 5);
  return {events, truncated: !!cursor};
}

async function mcLoadAll(options = {}) {
  if (!mcState.mounted || !mcState.nodes || !state.session) return;
  const load = ++mcState.loadSerial;
  const mount = mcState.mountId;
  const nodes = mcState.nodes;
  if (!options.quiet) nodes.status.textContent = "正在读取已授权的连接状态…";
  const settled = await Promise.allSettled([
    api("connect_host", {}),
    api("connect_pending_pairings", {}),
    api("connect_pending_grants", {}),
    api("connect_devices", {}),
    mcFetchAllEvents(),
  ]);
  if (!mcState.mounted || load !== mcState.loadSerial || mount !== mcState.mountId || nodes !== mcState.nodes) return;
  const [hostResult, pairingResult, grantResult, deviceResult, eventResult] = settled;
  if (hostResult.status === "rejected") {
    mcRenderFatal(mcSafeError(hostResult.reason));
    return;
  }
  const host = hostResult.value;
  if (!host || typeof host.installation_id !== "string" || !host.installation_id) {
    mcRenderFatal("无法读取本机安装标识。");
    return;
  }
  mcState.host = host;
  nodes.status.classList.remove("warn");
  nodes.status.textContent = options.quiet ? "" : "";
  mcRenderHost();
  mcRenderPairings(pairingResult.status === "fulfilled" ? pairingResult.value : null, pairingResult.status === "rejected" ? pairingResult.reason : null);
  mcRenderGrantRequests(grantResult.status === "fulfilled" ? grantResult.value : null, grantResult.status === "rejected" ? grantResult.reason : null);
  if (deviceResult.status === "fulfilled" && deviceResult.value && Array.isArray(deviceResult.value.devices)) {
    mcState.devices = deviceResult.value.devices;
    mcState.nextCursor = deviceResult.value.next_cursor || null;
    mcRenderDevices();
  } else {
    mcState.devices = [];
    mcState.nextCursor = null;
    mcRenderDeviceError(deviceResult.status === "rejected" ? deviceResult.reason : new Error("读取设备失败。"));
  }
  if (eventResult.status === "fulfilled" && eventResult.value && Array.isArray(eventResult.value.events)) {
    mcState.events = eventResult.value.events;
    mcState.eventsTruncated = !!eventResult.value.truncated;
    mcRenderEvents();
  } else {
    mcState.events = [];
    mcRenderEventError(eventResult.status === "rejected" ? eventResult.reason : new Error("读取记录失败。"));
  }
}

function mcRenderFatal(message) {
  if (!mcState.nodes) return;
  const {hostBox, status, pairList, lookupOut, grantList, deviceList, deviceMore, eventList} = mcState.nodes;
  hostBox.replaceChildren();
  status.textContent = message || "新设备接入暂不可用。";
  status.classList.add("warn");
  pairList.replaceChildren(mcEmptyNote("未读取待核对请求。"));
  lookupOut.replaceChildren();
  grantList.replaceChildren(mcEmptyNote("未读取应用申请。"));
  deviceList.replaceChildren(mcEmptyNote("未读取设备。"));
  deviceMore.replaceChildren();
  eventList.replaceChildren(mcEmptyNote("未读取请求记录。"));
  mcState.host = null;
  mcClearLookup({message: ""});
}

function mcRenderHost() {
  const host = mcState.host;
  const nodes = mcState.nodes;
  if (!host || !nodes) return;
  const box = nodes.hostBox;
  box.replaceChildren();
  const idRow = mcMake("div", "mc-host-id");
  idRow.append(mcMake("span", "mc-host-label", "主机标识"), mcMake("code", "mc-host-code", host.installation_id));
  const methods = Array.isArray(host.connection_methods) ? host.connection_methods : [];
  const methodNames = methods.map(value => MC_METHOD_LABELS[value] || "仅显式支持的方式").join("、") || "HTTPS 直连";
  const methodRow = mcMake("div", "mc-host-method");
  methodRow.append(mcMake("span", "mc-host-label", "连接方式"), mcMake("span", "", methodNames));
  box.append(idRow, methodRow);
}

function mcRenderPairings(data, error) {
  const nodes = mcState.nodes;
  if (!nodes) return;
  const list = nodes.pairList;
  list.replaceChildren();
  if (error) {
    list.append(mcMake("p", "warn mc-inline-error", mcSafeError(error, "读取待核对请求失败。")));
    return;
  }
  const requests = data && Array.isArray(data.requests) ? data.requests : [];
  mcState.pairings = requests;
  if (mcState.lookup && !requests.some(item => item.request_id === mcState.lookup.view.request_id)) {
    mcClearLookup({message: "该请求已不在待处理列表中，请重新核对。"});
  }
  if (!requests.length) {
    list.append(mcEmptyNote("暂无待核对的设备登记请求。"));
    return;
  }
  for (const request of requests) {
    const card = mcMake("div", "mc-request-card");
    const approved = request.status === "approved";
    const head = mcMake("div", "mc-card-head");
    head.append(mcMake("strong", "mc-card-title", request.device_label || "未命名设备"),
      approved ? mcTag("已批准 · 等待领取") : mcTag("待核对"));
    const meta = mcMake("div", "mc-meta-grid");
    meta.append(mcMetaLine("请求编号", String(request.request_id || "").slice(0, 22) + "…"),
      mcMetaLine("创建时间", request.created_at, true), mcMetaLine("请求到期", request.expires_at, true));
    card.append(head, meta, mcMake("p", "note", approved
      ? "已批准登记，等待新电脑领取设备凭据；这不会授予记忆读取权。"
      : "请在对方设备上核对短码后，在上方手动输入。"));
    list.append(card);
  }
}

function mcClearLookup({message = "", clearInput = false} = {}) {
  mcState.lookupSerial++;
  mcState.lookup = null;
  mcState.lookupBusy = false;
  mcState.lookupNodes = null;
  const nodes = mcState.nodes;
  if (nodes) {
    if (clearInput) nodes.codeInput.value = "";
    nodes.lookupOut.replaceChildren();
    if (message) nodes.codeStatus.textContent = message;
  }
}

async function mcLookupPairing() {
  const nodes = mcState.nodes;
  if (!nodes || mcState.lookupBusy) return;
  const raw = mcNormalizeCode(nodes.codeInput.value);
  mcClearLookup({message: ""});
  if (!raw) {
    nodes.codeStatus.textContent = "请输入 8 位短码，例如 ABCD-EFGH。";
    nodes.codeInput.focus();
    return;
  }
  const serial = ++mcState.lookupSerial;
  const mount = mcState.mountId;
  mcState.lookupBusy = true;
  nodes.codeButton.disabled = true;
  nodes.lookupOut.replaceChildren(mcMake("p", "note", "正在核对短码与该请求的当前状态…"));
  try {
    const view = await api("connect_lookup_pairing", {user_code: mcDisplayCode(raw)});
    if (!mcState.mounted || mount !== mcState.mountId || serial !== mcState.lookupSerial || nodes !== mcState.nodes) return;
    mcState.lookup = {view, code: raw};
    mcRenderLookup();
    // A lookup advances the global rate-limit epoch; refresh device epochs so
    // a later revocation from an expanded device is not spuriously stale.
    mcRefreshDevicesOnly();
  } catch (error) {
    if (!mcState.mounted || mount !== mcState.mountId || serial !== mcState.lookupSerial || nodes !== mcState.nodes) return;
    mcState.lookup = null;
    nodes.lookupOut.replaceChildren();
    nodes.codeStatus.textContent = mcSafeError(error, "短码核对失败，请稍后重试。");
    mcLoadAll({quiet: true});
  } finally {
    if (mcState.nodes === nodes && serial === mcState.lookupSerial) {
      mcState.lookupBusy = false;
      nodes.codeButton.disabled = false;
    }
  }
}

function mcRenderLookup() {
  const nodes = mcState.nodes;
  const lookup = mcState.lookup;
  if (!nodes || !lookup) return;
  const view = lookup.view;
  const box = mcMake("div", "mc-lookup-card");
  const head = mcMake("div", "mc-card-head");
  head.append(mcMake("strong", "", "已核对到一条待处理的登记请求"), mcTag("请人工确认"));
  const meta = mcMake("div", "mc-meta-grid");
  meta.append(
    mcMetaLine("设备名称", view.device_label),
    mcMetaLine("主机标识", view.installation_id),
    mcMetaLine("登记请求", String(view.request_id || "").slice(0, 22) + "…"),
    mcMetaLine("创建时间", view.created_at, true),
    mcMetaLine("请求到期", view.expires_at, true),
  );
  const code = mcMake("div", "mc-code-display");
  code.append(mcMake("span", "mc-code-label-small", "已输入的短码"), mcMake("code", "", mcDisplayCode(lookup.code)));
  box.append(head, meta, code);
  if (mcState.host && view.installation_id !== mcState.host.installation_id) {
    box.append(mcMake("p", "warn", "这条请求的主机标识与当前安装不一致，已拒绝继续操作。"));
    nodes.lookupOut.replaceChildren(box);
    mcState.lookupNodes = {approve: null, deny: null, check: null};
    return;
  }
  if (!mcCanWrite()) {
    box.append(mcMake("p", "note mc-readonly-inline", "当前为只读模式，只能核对，不能批准或拒绝。"));
    nodes.lookupOut.replaceChildren(box);
    mcState.lookupNodes = {approve: null, deny: null, check: null};
    return;
  }
  const checkLabel = mcMake("label", "mc-confirm-check");
  const check = document.createElement("input");
  check.type = "checkbox";
  check.id = "mcPairAcknowledged";
  checkLabel.append(check, mcMake("span", "", "我已在新电脑上核对设备名称与短码，并确认这是我发起的请求。"));
  const actions = mcMake("div", "mc-card-actions");
  const deny = mcAction("拒绝登记", "outline danger", () => mcConfirmDenyPairing());
  const approve = mcAction("确认登记设备", "primary", () => mcDecidePairing("approve"));
  approve.disabled = true;
  check.onchange = () => {
    if (mcState.lookupNodes && mcState.lookupNodes.approve) mcState.lookupNodes.approve.disabled = !check.checked || mcState.lookupBusy;
  };
  actions.append(deny, approve);
  box.append(checkLabel, actions, mcMake("p", "note", "登记后设备仍为 0 个有效授权。批准只会登记设备，不会读取或发送任何记忆。"));
  nodes.lookupOut.replaceChildren(box);
  mcState.lookupNodes = {approve, deny, check};
}

function mcConfirmDenyPairing() {
  const lookup = mcState.lookup;
  if (!lookup) return;
  mcOpenConfirm({
    title: "拒绝这次设备登记？",
    message: `将拒绝「${lookup.view.device_label}」的登记请求。拒绝后请求不能再次批准，对方需要重新获取短码。`,
    confirmLabel: "拒绝登记", danger: true,
    onConfirm: () => mcDecidePairing("deny", true),
    successMessage: "已拒绝设备登记请求。",
  });
}

async function mcDecidePairing(decision, fromConfirm = false) {
  const lookup = mcState.lookup;
  const nodes = mcState.nodes;
  if (!lookup || !nodes || mcState.lookupBusy) return;
  if (decision === "approve" && (!mcState.lookupNodes || !mcState.lookupNodes.check || !mcState.lookupNodes.check.checked)) return;
  const serial = mcState.lookupSerial;
  const mount = mcState.mountId;
  mcState.lookupBusy = true;
  if (mcState.lookupNodes) {
    for (const control of Object.values(mcState.lookupNodes)) if (control) control.disabled = true;
  }
  try {
    await api("connect_decide_pairing", {
      request_id: lookup.view.request_id,
      user_code: mcDisplayCode(lookup.code),
      decision,
      expected_epoch: lookup.view.epoch,
    });
    if (!mcState.mounted || mount !== mcState.mountId || serial !== mcState.lookupSerial || nodes !== mcState.nodes) return;
    const label = lookup.view.device_label;
    mcClearLookup({message: "", clearInput: true});
    if (fromConfirm) {
      return {device_label: label, decision};
    } else {
      mcShowToast(decision === "approve" ? "设备已登记，目前为 0 个有效授权。" : "已拒绝设备登记请求。");
      mcLoadAll({quiet: true});
    }
  } catch (error) {
    if (!mcState.mounted || mount !== mcState.mountId || serial !== mcState.lookupSerial || nodes !== mcState.nodes) return;
    const message = mcSafeError(error, "本次操作未完成，请重新核对短码。");
    mcClearLookup({message: fromConfirm ? "" : message});
    mcLoadAll({quiet: true});
    if (fromConfirm) throw Error(message);
  }
}

function mcRenderGrantRequests(data, error) {
  const nodes = mcState.nodes;
  if (!nodes) return;
  const list = nodes.grantList;
  list.replaceChildren();
  if (error) {
    list.append(mcMake("p", "warn mc-inline-error", mcSafeError(error, "读取应用申请失败。")));
    return;
  }
  const requests = data && Array.isArray(data.requests) ? data.requests : [];
  mcState.grants = requests;
  if (!requests.length) {
    list.append(mcEmptyNote("暂无待审批的应用读取申请。"));
    return;
  }
  for (const request of requests) {
    const card = mcMake("div", "mc-request-card");
    const approved = request.status === "approved";
    const head = mcMake("div", "mc-card-head");
    head.append(mcMake("strong", "mc-card-title", request.app_label || "未命名应用"),
      approved ? mcTag("已批准 · 等待领取") : mcTag("待审批"));
    const meta = mcMake("div", "mc-meta-grid");
    meta.append(
      mcMetaLine("设备", request.device_label || request.device_id),
      mcMetaLine("应用实例", request.app_instance_id),
      mcMetaLine("申请到期", request.expires_at, true),
    );
    if (approved) {
      card.append(head, meta, mcMake("p", "note", "可信端已批准，等待新电脑领取凭据；领取前不会获得读取权限。"));
    } else {
      const actionLine = mcMake("div", "mc-card-actions");
      actionLine.append(mcMake("span", "note mc-grow", "只读工作偏好 · 需逐句核对"),
        mcAction(state.session.readonly ? "查看申请" : "核对并审批", state.session.readonly ? "outline" : "primary", () => mcOpenGrantRequest(request)));
      card.append(head, meta, actionLine);
    }
    list.append(card);
  }
}

function mcSetMainContext(contextNode, titleText, backText = "", meta = null) {
  contextNode.replaceChildren();
  const row = mcMake("div", "mc-dialog-context-row");
  row.append(mcMake("h3", "", titleText));
  if (backText) row.append(mcTag(backText, backText === "可信端试读" ? "mc-trial-tag" : ""));
  contextNode.append(row);
  if (meta) contextNode.append(meta);
}

function mcOpenMainDialog(kind, titleText) {
  const dialog = document.getElementById("connectDialog");
  if (!dialog) return null;
  const serial = ++mcState.dialogSerial;
  mcState.previewSerial++;
  mcState.trialSerial++;
  mcState.dialogKind = kind;
  mcState.grantEditor = null;
  if (!dialog.open) mcState.opener = document.activeElement;
  const head = mcMake("div", "mc-dialog-head");
  const heading = mcMake("h2", "", titleText);
  heading.id = "connectDialogTitle";
  const close = mcMake("button", "mc-icon-button");
  close.type = "button";
  close.setAttribute("aria-label", "关闭弹窗");
  close.append(icon("close", 18));
  close.onclick = () => mcCloseDialog(dialog);
  head.append(heading, close);
  const context = mcMake("div", "mc-dialog-context");
  const body = mcMake("div", "mc-dialog-body");
  const foot = mcMake("div", "mc-dialog-foot");
  dialog.replaceChildren(head, context, body, foot);
  dialog.scrollTop = 0;
  if (!dialog.open) dialog.showModal();
  return {dialog, serial, mountId: mcState.mountId, body, context, foot, close, heading};
}

function mcGrantContext(request) {
  const box = mcMake("div", "mc-context-grid");
  const entries = [
    ["应用", request.app_label], ["设备", request.device_label || request.device_id],
    ["应用实例", request.app_instance_id], ["到期时间", request.expires_at],
  ];
  for (const [label, value] of entries) {
    const item = mcMake("div", "mc-context-item");
    item.append(mcMake("span", "mc-meta-label", label));
    if (label === "到期时间") item.append(mcTimeNode(value));
    else item.append(mcMake("span", "mc-context-value", value || "未知"));
    box.append(item);
  }
  return box;
}

function mcDialogFooter(foot, items) {
  foot.replaceChildren();
  for (const item of items) if (item) foot.append(item);
}

function mcCloseButton(dialog) {
  return mcAction("关闭", "outline", () => mcCloseDialog(dialog));
}

function mcEditorActionsDisabled(editor, disabled) {
  if (!editor || !editor.nodes) return;
  for (const node of editor.nodes.allControls) node.disabled = disabled;
  if (!disabled && editor.nodes.approve) editor.nodes.approve.disabled = !mcEditorCanApprove(editor);
  if (!disabled && editor.nodes.select) editor.nodes.select.disabled = state.session.readonly;
}

function mcEditorCanApprove(editor) {
  const preview = editor && editor.preview;
  if (!preview || state.session.readonly || editor.busy || editor.previewing || editor.selected.size < 1) return false;
  const previewIds = (preview.items || []).map(item => item.item_id).sort();
  const selectedIds = [...editor.selected].sort();
  return previewIds.length === selectedIds.length && previewIds.every((id, index) => id === selectedIds[index]) &&
    preview.duration_hours === editor.duration;
}

function mcInvalidateGrantPreview(editor, text = "") {
  mcState.previewSerial++;
  editor.preview = null;
  editor.previewing = false;
  editor.previewSerial = mcState.previewSerial;
  if (editor.nodes.approve) editor.nodes.approve.disabled = true;
  if (editor.nodes.status) editor.nodes.status.textContent = text;
  if (editor.nodes.expiry) editor.nodes.expiry.replaceChildren(mcMake("span", "note", "选择条目后重新计算"));
}

async function mcOpenGrantRequest(request) {
  const setup = mcOpenMainDialog("grant", "核对应用读取申请");
  if (!setup) return;
  const {dialog, serial, mountId, context, body, foot} = setup;
  context.replaceChildren();
  mcSetMainContext(context, `${request.app_label || "应用"} · 逐句核对`, "待审批", mcGrantContext(request));
  foot.replaceChildren(mcCloseButton(dialog));
  body.replaceChildren(mcMake("p", "note", "正在读取当前可分享条目的最新原文…"));
  try {
    const initial = await api("connect_preview_grant", {request_id: request.request_id, duration_hours: 24});
    if (!mcState.mounted || mountId !== mcState.mountId || serial !== mcState.dialogSerial || !dialog.open || mcState.dialogKind !== "grant") return;
    if (!initial || !Array.isArray(initial.available_items) || !initial.available_items.length) {
      mcShowMainError(setup, "当前没有可核验并分享的条目，无法批准。", null);
      return;
    }
    const editor = {
      setup, requestId: request.request_id, epoch: initial.epoch, deviceLabel: request.device_label || request.device_id,
      appLabel: request.app_label || "应用", appInstanceId: request.app_instance_id,
      available: initial.available_items, selected: new Set(), duration: 24, preview: null,
      previewing: false, busy: false, previewSerial: mcState.previewSerial, nodes: {},
    };
    mcState.grantEditor = editor;
    mcRenderGrantEditor(editor, initial);
  } catch (error) {
    if (!mcState.mounted || mountId !== mcState.mountId || serial !== mcState.dialogSerial || !dialog.open) return;
    mcShowMainError(setup, mcSafeError(error, "读取可分享条目失败，请稍后重试。"), null);
  }
}

function mcRenderGrantEditor(editor, initial) {
  const {setup} = editor;
  const {dialog, body, foot} = setup;
  const summary = mcMake("section", "mc-grant-summary");
  summary.append(mcMake("h3", "", "选择允许此应用读取的原文"));
  const sourceNote = state.session.local
    ? "来源：SQLite 当前只读快照。下面每一条均来自最新核验；未选中的内容不会进入这次授权。"
    : "来源：WeKnora 主知识库原始 Markdown。下面每一条均来自最新回源核验；只有索引片段的条目不会出现。";
  summary.append(mcMake("p", "note", sourceNote));

  const list = mcMake("div", "mc-check-list");
  list.setAttribute("role", "group");
  list.setAttribute("aria-label", "可分享的原文条目");
  const checks = [];
  for (const item of editor.available) {
    const label = mcMake("label", "mc-check");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = item.item_id;
    checkbox.checked = false;
    checkbox.disabled = editor.busy;
    const textWrap = mcMake("span", "mc-check-content");
    textWrap.append(mcMake("span", "mc-check-text", item.text));
    textWrap.append(mcMake("small", "mc-check-meta", `受控键 ${item.key}`));
    label.append(checkbox, textWrap);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) editor.selected.add(item.item_id);
      else editor.selected.delete(item.item_id);
      mcInvalidateGrantPreview(editor, editor.selected.size ? "选择已变化，正在重新核验…" : "尚未选择任何条目。");
      mcSyncGrantCount(editor);
      mcRequestGrantPreview(editor);
    });
    checks.push(checkbox);
    list.append(label);
  }

  const controls = mcMake("div", "mc-grant-controls");
  const durationWrap = mcMake("label", "mc-inline-select", "有效期");
  const select = document.createElement("select");
  select.setAttribute("aria-label", "授权有效期");
  select.add(new Option("24 小时（推荐）", "24"));
  select.add(new Option("1 小时", "1"));
  select.value = "24";
  select.disabled = state.session.readonly;
  select.onchange = () => {
    editor.duration = Number(select.value);
    mcInvalidateGrantPreview(editor, editor.selected.size ? "期限已变化，正在重新核验…" : "尚未选择任何条目。");
    mcSyncGrantCount(editor);
    mcRequestGrantPreview(editor);
  };
  durationWrap.append(select);
  const count = mcMake("p", "mc-selection-count");
  count.setAttribute("aria-live", "polite");
  const expiry = mcMake("div", "mc-expiry-line");
  expiry.append(mcMake("span", "mc-meta-label", "预计到期"), mcMake("span", "note", "选择条目后重新计算"));
  controls.append(durationWrap, count);

  const status = mcMake("p", "note mc-preview-status");
  status.setAttribute("role", "status");
  const impact = mcMake("div", "mc-impact");
  impact.append(mcMake("strong", "", "配置与权限影响"),
    mcMake("p", "note", "批准后仅此应用可读取所选条目，不提供目录、项目原文、历史或写入权限。不会更改新电脑的数据库、后端或采集；配置确认与首轮试读由新电脑完成。已交付给应用的文字可能留在对方记录中。"));

  body.replaceChildren(summary, list, controls, expiry, status, impact);

  const deny = mcAction("拒绝申请", "outline danger", () => mcShowGrantDeny(editor));
  const cancel = mcCloseButton(dialog);
  const approve = mcAction("批准只读授权", "primary", () => mcSubmitGrantDecision(editor, "approve"));
  approve.disabled = true;
  deny.disabled = state.session.readonly;
  mcDialogFooter(foot, [cancel, mcMake("span", "mc-grow"), deny, approve]);
  editor.nodes = {list, checks, select, count, expiry, status, approve, deny, allControls: []};
  // Include every checkbox in the busy lock even if the select is temporarily
  // preserved for inspection in a read-only session.
  editor.nodes.allControls = [select, deny, approve, setup.close, ...checks];
  mcSyncGrantCount(editor);
}

function mcSyncGrantCount(editor) {
  if (!editor.nodes.count) return;
  const n = editor.selected.size;
  const suffix = state.session.readonly ? " · 只读会话不能批准" : "";
  editor.nodes.count.textContent = n ? `已选 ${n} 条 · 仅此应用${suffix}` : `尚未选择条目${suffix}`;
}

function mcRequestGrantPreview(editor) {
  if (!editor || mcState.grantEditor !== editor) return;
  const serial = ++mcState.previewSerial;
  editor.previewSerial = serial;
  editor.preview = null;
  editor.previewing = false;
  if (editor.nodes.approve) editor.nodes.approve.disabled = true;
  const ids = editor.available.filter(item => editor.selected.has(item.item_id)).map(item => item.item_id);
  if (!ids.length) {
    if (editor.nodes.status) editor.nodes.status.textContent = "至少选择一条原文后才能批准。";
    return;
  }
  editor.previewing = true;
  if (editor.nodes.status) editor.nodes.status.textContent = "正在核对所选条目的最新原文与期限…";
  api("connect_preview_grant", {request_id: editor.requestId, item_ids: ids, duration_hours: editor.duration})
    .then(result => {
      if (!mcState.mounted || mcState.grantEditor !== editor || mcState.dialogKind !== "grant" ||
          serial !== mcState.previewSerial || !editor.setup.dialog.open) return;
      if (!result || !Array.isArray(result.items) || !Array.isArray(result.available_items)) {
        mcShowMainError(editor.setup, "预览返回不完整，旧预览已清空，请重新打开申请。", null);
        return;
      }
      editor.previewing = false;
      editor.preview = result;
      editor.epoch = result.epoch;
      mcUpdateGrantPreview(editor, result);
    })
    .catch(error => {
      if (!mcState.mounted || mcState.grantEditor !== editor || serial !== mcState.previewSerial || !editor.setup.dialog.open) return;
      mcShowMainError(editor.setup, mcSafeError(error, "预览已失效，旧内容已清空，请重新打开申请。"), null);
      mcLoadAll({quiet: true});
    });
}

function mcUpdateGrantPreview(editor, preview) {
  const {nodes} = editor;
  if (!nodes) return;
  nodes.expiry.replaceChildren(mcMake("span", "mc-meta-label", "预计到期"), mcTimeNode(preview.expires_at, "时间未知"));
  const count = (preview.items || []).length;
  nodes.status.textContent = `已核对 ${count} 条原文 · ${preview.duration_hours} 小时只读授权 · 批准时以当前内容版本为准。`;
  nodes.approve.disabled = !mcEditorCanApprove(editor);
}

function mcShowMainError(setup, message, retry) {
  if (!setup || !setup.dialog.open || setup.serial !== mcState.dialogSerial) return;
  mcState.previewSerial++;
  mcState.trialSerial++;
  mcState.grantEditor = null;
  setup.dialog.oncancel = null;
  setup.close.disabled = false;
  setup.body.replaceChildren();
  const box = mcMake("div", "mc-dialog-error");
  box.setAttribute("role", "alert");
  const title = mcMake("h3", "", "当前内容未通过核验");
  box.append(title, mcMake("p", "warn", message), mcMake("p", "note", "旧预览和候选正文已从本页清空。请刷新状态后重新打开申请。"));
  setup.body.append(box);
  const buttons = [mcCloseButton(setup.dialog)];
  if (typeof retry === "function") buttons.push(mcAction("重新读取", "primary", retry));
  mcDialogFooter(setup.foot, buttons);
}

function mcShowGrantDeny(editor) {
  if (!editor || mcState.grantEditor !== editor || state.session.readonly || editor.busy) return;
  const {foot} = editor.setup;
  const cancel = mcAction("返回", "outline", () => mcRestoreGrantActions(editor));
  const confirm = mcAction("确认拒绝申请", "primary danger", () => mcSubmitGrantDecision(editor, "deny"));
  const row = mcMake("div", "mc-inline-confirm");
  row.append(mcMake("span", "", "拒绝后应用仍可重新申请，其他有效授权不受影响。"), cancel, confirm);
  foot.replaceChildren(row);
  editor.nodes.inlineDeny = row;
  cancel.focus();
}

function mcRestoreGrantActions(editor) {
  if (!editor || mcState.grantEditor !== editor) return;
  mcDialogFooter(editor.setup.foot, [mcCloseButton(editor.setup.dialog), mcMake("span", "mc-grow"), editor.nodes.deny, editor.nodes.approve]);
  editor.nodes.approve.disabled = !mcEditorCanApprove(editor);
}

async function mcSubmitGrantDecision(editor, decision) {
  if (!editor || mcState.grantEditor !== editor || editor.busy) return;
  if (decision === "approve" && !mcEditorCanApprove(editor)) return;
  const preview = editor.preview;
  const args = {
    request_id: editor.requestId,
    decision,
    expected_epoch: (preview && preview.epoch) || editor.epoch,
  };
  if (decision === "approve") {
    args.item_ids = (preview.items || []).map(item => item.item_id);
    args.manifest_version = preview.manifest_version;
    args.preview_version = preview.preview_version;
    args.duration_hours = preview.duration_hours;
  }
  const serial = editor.previewSerial;
  const mountId = editor.setup.mountId;
  editor.busy = true;
  mcEditorActionsDisabled(editor, true);
  editor.setup.dialog.oncancel = event => { if (editor.busy) event.preventDefault(); };
  editor.nodes.status.textContent = decision === "approve" ? "正在核对并批准只读授权…" : "正在拒绝申请…";
  try {
    await api("connect_decide_grant", args);
    if (!mcState.mounted || mountId !== mcState.mountId || mcState.grantEditor !== editor ||
        serial !== mcState.previewSerial || !editor.setup.dialog.open) return;
    mcState.previewSerial++;
    mcState.grantEditor = null;
    editor.setup.dialog.oncancel = null;
    editor.setup.close.disabled = false;
    editor.setup.body.replaceChildren();
    const done = mcMake("div", "mc-outcome");
    done.append(mcTag(decision === "approve" ? "申请已批准" : "申请已拒绝"),
      mcMake("p", "", decision === "approve"
        ? "只读授权已写入主机状态。新电脑仍需自行领取凭据并确认客户端配置；本页不会自动修改配置或发送令牌。"
        : "该申请已拒绝，设备登记及其他有效授权不受影响。"));
    editor.setup.body.append(done);
    mcDialogFooter(editor.setup.foot, [mcCloseButton(editor.setup.dialog)]);
    mcShowToast(decision === "approve" ? "已批准只读授权。" : "已拒绝应用读取申请。");
    mcLoadAll({quiet: true});
  } catch (error) {
    if (!mcState.mounted || mountId !== mcState.mountId || mcState.grantEditor !== editor || serial !== mcState.previewSerial || !editor.setup.dialog.open) return;
    editor.setup.dialog.oncancel = null;
    mcShowMainError(editor.setup, mcSafeError(error, "本次审批未完成，旧预览已清空，请重新核对。"), null);
    mcLoadAll({quiet: true});
  }
}

function mcRefreshDevicesOnly() {
  if (!mcState.mounted || !mcState.nodes) return;
  const serial = ++mcState.devicesSerial;
  const mount = mcState.mountId;
  api("connect_devices", {}).then(data => {
    if (!mcState.mounted || mount !== mcState.mountId || serial !== mcState.devicesSerial || !mcState.nodes) return;
    if (!data || !Array.isArray(data.devices)) return;
    mcState.devices = data.devices;
    mcState.nextCursor = data.next_cursor || null;
    mcRenderDevices();
  }).catch(() => {});
}

function mcRenderDevices() {
  const nodes = mcState.nodes;
  if (!nodes) return;
  nodes.deviceList.replaceChildren();
  nodes.deviceMore.replaceChildren();
  if (!mcState.devices.length) {
    nodes.deviceList.append(mcEmptyNote("还没有已登记的远程设备。"));
    return;
  }
  for (const device of mcState.devices) nodes.deviceList.append(mcDeviceNode(device));
  if (mcState.nextCursor) {
    const more = mcAction("加载更多设备", "outline", () => mcLoadMoreDevices(more));
    nodes.deviceMore.append(more);
  }
}

function mcRenderDeviceError(error) {
  const nodes = mcState.nodes;
  if (!nodes) return;
  nodes.deviceList.replaceChildren(mcMake("p", "warn mc-inline-error", mcSafeError(error, "读取设备失败。")));
  nodes.deviceMore.replaceChildren(mcAction("重试", "outline", () => mcLoadAll({quiet: true})));
}

function mcDeviceNode(device) {
  const details = mcMake("details", "mc-device");
  details.dataset.deviceId = device.device_id;
  const summary = mcMake("summary", "mc-device-summary");
  const info = mcMake("span", "mc-device-info");
  info.append(mcMake("strong", "mc-device-name", device.label));
  const chips = mcMake("span", "mc-device-chips");
  const status = mcMake("span", "mc-status-chip mc-device-status", MC_DEVICE_STATUS[device.status] || "状态未知");
  const presence = MC_PRESENCE[device.presence] || MC_PRESENCE.unknown;
  const presenceChip = mcMake("span", `mc-presence mc-presence-${device.presence || "unknown"}`);
  const dot = mcMake("i", "mc-presence-dot");
  dot.setAttribute("aria-hidden", "true");
  presenceChip.append(dot, mcMake("span", "", presence));
  chips.append(status, presenceChip);
  info.append(chips);
  const counts = mcMake("span", "mc-device-counts");
  counts.append(mcMake("span", "", `${Number(device.active_grant_count) || 0} 个有效授权`),
    mcMake("span", "mc-device-expiry", "登记至 "), mcTimeNode(device.registration_expires_at));
  summary.append(info, counts);
  const body = mcMake("div", "mc-device-body");
  details.append(summary, body);
  details.addEventListener("toggle", () => {
    if (details.open) mcLoadDeviceDetail(details, body, device);
    else {
      body.dataset.request = String(++mcState.detailSerial);
      body.replaceChildren();
    }
  });
  return details;
}

async function mcLoadDeviceDetail(details, body, device) {
  if (!mcState.mounted || !mcState.nodes) return;
  const serial = ++mcState.detailSerial;
  const mount = mcState.mountId;
  body.dataset.request = String(serial);
  body.replaceChildren(mcMake("p", "note", "正在读取设备登记与应用状态…"));
  try {
    const detail = await api("connect_device", {device_id: device.device_id});
    if (!mcState.mounted || mount !== mcState.mountId || serial !== mcState.detailSerial || !details.isConnected || body.dataset.request !== String(serial)) return;
    mcRenderDeviceDetail(details, body, detail);
  } catch (error) {
    if (!mcState.mounted || mount !== mcState.mountId || serial !== mcState.detailSerial || !details.isConnected || body.dataset.request !== String(serial)) return;
    body.replaceChildren(mcMake("p", "warn", mcSafeError(error, "读取设备详情失败。")));
    body.append(mcAction("重试", "outline", () => mcLoadDeviceDetail(details, body, device)));
  }
}

function mcRenderDeviceDetail(details, body, detail) {
  body.replaceChildren();
  const overview = mcMake("div", "mc-detail-overview");
  const methods = Array.isArray(detail.connection_methods) ? detail.connection_methods : [];
  const methodText = methods.map(value => MC_METHOD_LABELS[value] || "显式支持的方式").join("、") || "HTTPS 直连";
  const statusText = MC_DEVICE_STATUS[detail.status] || "状态未知";
  const presenceText = MC_PRESENCE[detail.presence] || MC_PRESENCE.unknown;
  overview.append(
    mcMetaLine("设备标识", detail.device_id),
    mcMetaLine("登记状态", statusText),
    mcMetaLine("在线状态", presenceText),
    mcMetaLine("连接方式", methodText),
    mcMetaLine("登记时间", detail.redeemed_at, true),
    mcMetaLine("登记到期", detail.registration_expires_at, true),
    mcMetaLine("有效授权", `${Number(detail.active_grant_count) || 0} 个`),
  );
  if (detail.revoked_at) overview.append(mcMetaLine("移除时间", detail.revoked_at, true));
  body.append(overview);

  const apps = Array.isArray(detail.applications) ? detail.applications : [];
  const appsHead = mcMake("div", "mc-apps-head");
  appsHead.append(mcMake("h4", "", "应用与授权"));
  if (detail.presence === "offline") appsHead.append(mcMake("span", "note", "设备离线不影响撤销。"));
  body.append(appsHead);
  const appsBox = mcMake("div", "mc-apps");
  if (!apps.length) appsBox.append(mcEmptyNote("此设备还没有应用授权或申请。"));
  for (const app of apps) {
    if (app.grant_id) mcState.grantLabels.set(app.grant_id, `${app.app_label || "应用"} · ${detail.label || "设备"}`);
    appsBox.append(mcAppRow(detail, app));
  }
  body.append(appsBox);

  if (detail.status !== "revoked" && mcCanWrite()) {
    const actions = mcMake("div", "mc-detail-actions");
    const pendingCount = apps.filter(app => app.status === "pending" || app.status === "approved").length;
    const remove = mcAction("移除整台设备", "outline danger", () => mcConfirmRevokeDevice(detail, pendingCount));
    actions.append(remove);
    body.append(actions);
  } else if (detail.status === "revoked") {
    body.append(mcMake("p", "note", "该设备已移除，其授权和待审请求不能恢复。重新登记会得到新的独立登记。"));
  } else if (detail.status !== "revoked") {
    body.append(mcMake("p", "note mc-readonly-inline", "当前为只读模式，不能移除设备或撤销授权。"));
  }
}

function mcAppRow(device, app) {
  const row = mcMake("div", "mc-app-row");
  const head = mcMake("div", "mc-app-head");
  head.append(mcMake("strong", "mc-app-name", app.app_label || "应用"),
    mcTag(MC_APP_STATUS[app.status] || "状态未知", app.status === "active" ? "mc-tag-active" : ""));
  row.append(head, mcMetaLine("应用实例", app.app_instance_id));
  const count = Number(app.allowed_item_count) || 0;
  row.append(mcMetaLine(app.status === "pending" || app.status === "approved" ? "已选择条目" : "已批准条目", `${count} 条`));
  const expires = mcMake("div", "mc-meta-line");
  const expiryLabel = app.status === "pending" || app.status === "approved" ? "申请到期" : app.status === "expired" ? "到期时间" : "授权到期";
  expires.append(mcMake("span", "mc-meta-label", expiryLabel), mcTimeNode(app.expires_at));
  row.append(expires);
  if (app.status === "active") {
    const readLine = mcMake("div", "mc-meta-line");
    readLine.append(mcMake("span", "mc-meta-label", "最近应用读取"));
    if (app.last_agent_read_at) readLine.append(mcTimeNode(app.last_agent_read_at));
    else readLine.append(mcMake("span", "note", "尚无成功读取记录"));
    row.append(readLine);
  }
  if (app.status === "expired") {
    row.append(mcMake("p", "note mc-handling", "应用授权已过期。主机不会自动续期；如仍需读取，请在新电脑重新申请。"));
  } else if (app.status === "revoked") {
    row.append(mcMake("p", "note mc-handling", "已撤销。后续读取会被拒绝；已交付的文字可能仍留在应用记录中。"));
  } else if (app.status === "target_changed") {
    row.append(mcMake("p", "note mc-handling", "记忆目标已变化，旧授权不能继续读取。请先核对绑定并重新授权。"));
  } else if (app.status === "approved") {
    row.append(mcMake("p", "note mc-handling", "可信端已批准，正在等待新电脑领取凭据。"));
  } else if (app.status === "pending") {
    row.append(mcMake("p", "note mc-handling", "此申请尚未由可信端批准，可在上方待审批列表中核对。"));
  }
  if (app.status === "active" && app.grant_id) {
    const actions = mcMake("div", "mc-card-actions");
    actions.append(mcAction("查看内容", "outline", () => mcOpenGrantDialog("preview", device, app)),
      mcAction("试读", "outline", () => mcOpenGrantDialog("trial", device, app)));
    if (mcCanWrite()) actions.append(mcAction("撤销", "outline danger", () => mcConfirmRevokeGrant(device, app)));
    row.append(actions);
  }
  return row;
}

function mcConfirmRevokeDevice(detail, pendingCount) {
  if (!mcCanWrite()) return;
  const opId = mcOperationId();
  mcOpenConfirm({
    title: "移除整台设备？",
    message: `将立即撤销「${detail.label}」的 ${Number(detail.active_grant_count) || 0} 个有效授权，并作废 ${pendingCount} 个待处理申请。离线设备也可以移除；登记记录会保留为已移除。已经交付给应用的文字可能仍留在对方记录中。`,
    confirmLabel: "移除整台设备", danger: true,
    onConfirm: () => api("connect_revoke", {
      object_type: "device", object_id: detail.device_id, epoch: detail.epoch, request_id: opId,
    }),
    successMessage: "整台设备已移除，其授权与待审请求已失效。",
  });
}

function mcConfirmRevokeGrant(device, app) {
  if (!mcCanWrite()) return;
  const opId = mcOperationId();
  mcOpenConfirm({
    title: "撤销这个应用的授权？",
    message: `将立即撤销「${device.label}」上「${app.app_label}」的只读授权。其他应用不受影响；离线设备同样可撤销。已经交付给该应用的文字可能仍留在对方记录中。`,
    confirmLabel: "撤销应用授权", danger: true,
    onConfirm: () => api("connect_revoke", {
      object_type: "grant", object_id: app.grant_id, epoch: device.epoch, request_id: opId,
    }),
    successMessage: "应用授权已撤销，下一次读取会立即被拒绝。",
  });
}

function mcOpenConfirm({title, message, confirmLabel, danger = false, onConfirm, successMessage = "操作已完成。"}) {
  const dialog = document.getElementById("connectConfirm");
  if (!dialog) return;
  const serial = ++mcState.confirmSerial;
  mcState.confirmBusy = false;
  mcState.confirmAction = onConfirm;
  const box = mcMake("div", "mc-confirm-box");
  const heading = mcMake("h2", "", title);
  heading.id = "connectConfirmTitle";
  const desc = mcMake("p", "mc-confirm-message", message);
  const error = mcMake("p", "warn mc-confirm-error");
  error.setAttribute("role", "alert");
  const actions = mcMake("div", "mc-dialog-foot mc-confirm-actions");
  const cancel = mcAction("取消", "outline", () => mcCloseDialog(dialog));
  const confirm = mcAction(confirmLabel, danger ? "primary danger" : "primary", async () => {
    if (mcState.confirmBusy || serial !== mcState.confirmSerial) return;
    mcState.confirmBusy = true;
    cancel.disabled = confirm.disabled = true;
    error.textContent = "";
    try {
      await mcState.confirmAction();
      if (!mcState.mounted || serial !== mcState.confirmSerial) return;
      mcCloseDialog(dialog);
      mcShowToast(successMessage);
      mcLoadAll({quiet: true});
    } catch (failure) {
      if (!mcState.mounted || serial !== mcState.confirmSerial || !dialog.open) return;
      mcState.confirmBusy = false;
      cancel.disabled = confirm.disabled = false;
      error.textContent = mcSafeError(failure, "操作未完成，请刷新后重试。");
      cancel.focus();
    }
  });
  actions.append(cancel, confirm);
  box.append(heading, desc, error, actions);
  dialog.replaceChildren(box);
  dialog.oncancel = event => { if (mcState.confirmBusy) event.preventDefault(); };
  if (!dialog.open) dialog.showModal();
  cancel.focus();
}

function mcOpenGrantDialog(mode, device, app) {
  const trial = mode === "trial";
  const setup = mcOpenMainDialog(trial ? "trial" : "preview", trial ? "可信端试读" : "已授权内容");
  if (!setup) return;
  setup.device = device;
  setup.app = app;
  const {dialog, serial, mountId, context, body, foot} = setup;
  context.replaceChildren();
  mcSetMainContext(context, `${app.app_label || "应用"} · ${device.label || "设备"}`, trial ? "可信端试读" : "授权明细", mcGrantContext({
    app_label: app.app_label, device_label: device.label, app_instance_id: app.app_instance_id, expires_at: app.expires_at,
  }));
  foot.replaceChildren(mcCloseButton(dialog));
  body.replaceChildren(mcMake("p", "note", trial ? "正在执行可信端试读。此操作不会作为应用读取，也不会发送给应用…" : "正在核对当前授权内容与原文状态…"));
  mcLoadGrantDialogContent(setup, device, app, trial);
}

function mcReloadGrantDialog(setup, device, app, trial) {
  if (!setup || !setup.dialog.open || setup.serial !== mcState.dialogSerial) return;
  const {body, foot, dialog} = setup;
  body.replaceChildren(mcMake("p", "note", trial ? "正在重新执行可信端试读…" : "正在重新核验当前授权内容…"));
  const close = mcCloseButton(dialog);
  mcDialogFooter(foot, [close]);
  mcLoadGrantDialogContent(setup, device, app, trial);
}

async function mcLoadGrantDialogContent(setup, device, app, trial) {
  const {dialog, serial, mountId, body, foot} = setup;
  const operationSerial = trial ? ++mcState.trialSerial : ++mcState.previewSerial;
  try {
    const result = trial
      ? await api("connect_trial_grant", {grant_id: app.grant_id})
      : await api("connect_preview_grant_state", {grant_id: app.grant_id});
    if (!mcState.mounted || mountId !== mcState.mountId || serial !== mcState.dialogSerial || !dialog.open ||
        (trial ? mcState.dialogKind !== "trial" || operationSerial !== mcState.trialSerial : mcState.dialogKind !== "preview" || operationSerial !== mcState.previewSerial)) return;
    body.replaceChildren();
    if (trial) mcRenderTrialContent(setup, result);
    else mcRenderGrantPreviewState(setup, result);
  } catch (error) {
    if (!mcState.mounted || mountId !== mcState.mountId || serial !== mcState.dialogSerial || !dialog.open) return;
    body.replaceChildren();
    const box = mcMake("div", "mc-dialog-error");
    box.setAttribute("role", "alert");
    box.append(mcMake("h3", "", trial ? "本次试读未返回内容" : "当前内容无法核验"),
      mcMake("p", "warn", mcSafeError(error, "记忆目标暂不可用，旧内容已清空。")),
      mcMake("p", "note", "旧内容已清空，没有展示缓存或旧预览。恢复原目标后可重试；已有效授权不会被自动删除。"));
    body.append(box);
    const retry = mcAction("重试", "primary", () => {
      mcReloadGrantDialog(setup, device, app, trial);
    });
    mcDialogFooter(foot, [mcCloseButton(dialog), retry]);
    if (trial) mcLoadAll({quiet: true});
  }
}

function mcRenderGrantPreviewState(setup, result) {
  const {body, foot, dialog} = setup;
  const status = result && result.status;
  if (status !== "active") {
    const reasons = Array.isArray(result && result.reasons) ? result.reasons : [];
    const messages = reasons.map(reason => MC_GRANT_REASON_LABELS[reason] || "当前授权状态已变化。");
    const box = mcMake("div", "mc-dialog-error");
    box.setAttribute("role", "alert");
    box.append(mcMake("h3", "", status === "review_required" ? "可分享清单已变化" : "此授权当前不可读取"),
      mcMake("p", "warn", messages.join(" ") || "当前授权状态已变化。"),
      mcMake("p", "note", "此前展示的正文已清空。请回到应用列表核对新状态。"));
    body.append(box);
    mcDialogFooter(foot, [mcCloseButton(dialog)]);
    mcLoadAll({quiet: true});
    return;
  }
  const items = Array.isArray(result.items) ? result.items : [];
  if (!items.length) {
    body.append(mcMake("p", "note", "本次核验没有仍可读取的条目，未展示旧正文。"));
    mcDialogFooter(foot, [mcCloseButton(dialog)]);
    return;
  }
  const note = mcMake("p", "note mc-verification-note", `本次核验 ${items.length} 条 · 授权到期 `);
  note.append(mcTimeNode(result.expires_at));
  const list = mcMake("div", "mc-item-list");
  for (const item of items) {
    const row = mcMake("div", "mc-item");
    row.append(mcMake("span", "mc-item-key", item.key), mcMake("p", "mc-item-text", item.text));
    list.append(row);
  }
  body.append(note, list, mcMake("p", "note", "这是可信端本次重新核验的结果。它不会自动发送给应用，也不会增加应用已读取的记录。"));
  mcDialogFooter(foot, [mcCloseButton(dialog), mcAction("重新核验", "outline", () => mcReloadGrantDialog(setup, setup.device, setup.app, false))]);
}

function mcRenderTrialContent(setup, result) {
  const {body, foot, dialog} = setup;
  const status = result && typeof result.status === "string" ? result.status : "unavailable";
  const head = mcMake("div", "mc-outcome-head");
  const statusLabel = ({ready: "试读完整", partial: "试读部分可用", empty: "没有选中条目", unavailable: "暂不可用"})[status] || "试读状态未知";
  head.append(mcTag(statusLabel, status === "ready" ? "mc-tag-active" : status === "unavailable" ? "mc-tag-warn" : "mc-trial-tag"));
  head.append(mcMake("span", "note", "可信端试读 · 不记为应用请求"));
  body.append(head);
  if (status === "unavailable") {
    body.append(mcMake("div", "mc-dialog-error", "记忆目标暂时不可用，本次未返回任何正文。旧试读已清空；授权仍保留，可在恢复后重试。"));
  } else {
    const items = Array.isArray(result.items) ? result.items : [];
    if (status === "partial") body.append(mcMake("p", "note warn", "部分条目未通过核验，已暂停发送；下面只列出本次核验通过的条目。"));
    if (items.length) {
      const list = mcMake("div", "mc-item-list");
      for (const item of items) {
        const row = mcMake("div", "mc-item");
        row.append(mcMake("span", "mc-item-key", item.key), mcMake("p", "mc-item-text", item.text));
        list.append(row);
      }
      body.append(list);
    } else {
      body.append(mcMake("p", "note", status === "empty" ? "当前没有选中可分享的条目。" : "本次试读未返回条目。"));
    }
    const reasons = result.coverage && Array.isArray(result.coverage.reasons) ? result.coverage.reasons : [];
    if (reasons.length) {
      const reasonList = mcMake("ul", "mc-reason-list");
      for (const reason of reasons) reasonList.append(mcMake("li", "", MC_COVERAGE_LABELS[reason] || "部分内容未完成核验。"));
      body.append(reasonList);
    }
  }
  body.append(mcMake("p", "note", "试读结果仅在此可信端显示，不会让应用获得新权限，也不会写入记忆。"));
  mcDialogFooter(foot, [mcCloseButton(dialog), mcAction("重新执行试读", "outline", () => mcReloadGrantDialog(setup, setup.device, setup.app, true))]);
  // Refresh event history and any epoch shown by the device list after the
  // trial event was recorded, without replacing this dialog.
  mcLoadAll({quiet: true});
}

async function mcLoadMoreDevices(button) {
  if (!mcState.mounted || !mcState.nextCursor || button.disabled) return;
  const serial = ++mcState.devicesSerial;
  const mount = mcState.mountId;
  button.disabled = true;
  button.textContent = "正在加载…";
  try {
    const data = await api("connect_devices", {cursor: mcState.nextCursor});
    if (!mcState.mounted || mount !== mcState.mountId || serial !== mcState.devicesSerial || !mcState.nodes) return;
    if (!data || !Array.isArray(data.devices)) throw Error("读取更多设备失败。");
    const seen = new Set(mcState.devices.map(item => item.device_id));
    for (const device of data.devices) if (!seen.has(device.device_id)) mcState.devices.push(device);
    mcState.nextCursor = data.next_cursor || null;
    mcRenderDevices();
  } catch (error) {
    if (mcState.mounted && mount === mcState.mountId && serial === mcState.devicesSerial) {
      button.disabled = false;
      button.textContent = "加载更多设备";
      if (mcState.nodes) mcState.nodes.status.textContent = mcSafeError(error, "读取更多设备失败。");
    }
  }
}

function mcRenderEvents() {
  const nodes = mcState.nodes;
  if (!nodes) return;
  nodes.eventList.replaceChildren();
  const calls = mcState.events.filter(event => event.event === "bootstrap.call").slice(-6).reverse();
  const trials = mcState.events.filter(event => event.event === "bootstrap.trial").slice(-6).reverse();
  const changes = mcState.events.filter(event => !["bootstrap.call", "bootstrap.trial"].includes(event.event)).slice(-8).reverse();
  const groups = [
    ["最近应用请求", calls, "尚无应用读取请求。"],
    ["可信端试读", trials, "尚无可信端试读记录。"],
    ["授权与设备变更", changes, "尚无授权或设备变更记录。"],
  ];
  for (const [title, events, emptyText] of groups) {
    const group = mcMake("section", "mc-event-group");
    group.append(mcMake("h4", "", title));
    const list = mcMake("div", "mc-event-list");
    if (!events.length) list.append(mcMake("p", "note mc-empty", emptyText));
    for (const event of events) list.append(mcEventRow(event));
    group.append(list);
    nodes.eventList.append(group);
  }
  if (mcState.eventsTruncated) nodes.eventList.append(mcMake("p", "note", "仅显示最近可读取的事件分页。"));
}

function mcEventRow(event) {
  const row = mcMake("div", "mc-event-row");
  const title = mcMake("span", "mc-event-title", MC_EVENT_LABELS[event.event] || "连接事件");
  const result = mcMake("span", "mc-event-result", MC_RESULT_LABELS[event.result] || event.result || "");
  const target = mcMake("span", "note mc-event-target");
  if (event.grant_id) target.textContent = mcState.grantLabels.get(event.grant_id) || `授权 ${String(event.grant_id).slice(0, 12)}…`;
  else if (event.event === "device.revoked") target.textContent = "设备登记";
  else if (String(event.event || "").startsWith("grant.")) target.textContent = "读取申请";
  else target.textContent = "主机连接";
  const time = mcTimeNode(event.time, "时间未知");
  row.append(title, target, result, time);
  if (event.event === "bootstrap.trial") row.classList.add("mc-event-trial");
  if (event.event === "bootstrap.call") row.classList.add("mc-event-call");
  return row;
}

function mcRenderEventError(error) {
  const nodes = mcState.nodes;
  if (!nodes) return;
  nodes.eventList.replaceChildren(mcMake("p", "warn mc-inline-error", mcSafeError(error, "读取请求记录失败。")));
}
