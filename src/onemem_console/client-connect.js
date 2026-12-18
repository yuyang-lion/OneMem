"use strict";

const cc$ = selector => document.querySelector(selector);
const ccEl = (tag, cls = "", text = "") => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== "") node.textContent = text;
  return node;
};
const ccBtn = (text, cls, handler) => {
  const node = ccEl("button", cls, text);
  node.type = "button";
  node.onclick = handler;
  return node;
};
const ccTime = value => {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return "时间未知";
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit",
      hour12: false, timeZoneName: "short",
    }).format(date);
  } catch {
    return value;
  }
};
const ccNotice = (text, warn = false) => {
  const box = cc$("#ccNotice");
  box.textContent = text || "";
  box.classList.toggle("warn", !!warn);
  box.hidden = !text;
};
const ccError = (selector, text) => {
  cc$(selector).textContent = text || "";
};

class ClientApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code || "";
  }
}

const ccState = {
  token: null,
  csrf: null,
  session: null,
  status: null,
  discovered: null,
  discoverSerial: 0,
  pairTimer: null,
  pairPolling: false,
  pairSerial: 0,
  grantTimers: new Map(),
  grantSerial: 0,
  trialSerial: 0,
  trialClient: "",
  configSerial: 0,
  configPlan: null,
};

function ccDeadSession(message = "本机会话已关闭，请重新运行新电脑接入。") {
  ccState.pairSerial++;
  ccState.discoverSerial++;
  clearTimeout(ccState.pairTimer);
  ccClearGrantTimers();
  ccState.trialSerial++;
  ccState.configSerial++;
  ccState.token = null;
  ccState.csrf = null;
  try {
    sessionStorage.removeItem("onemem-connector-session");
  } catch {}
  cc$("#ccApp").hidden = true;
  cc$("#ccGate").hidden = false;
  cc$("#ccGate").textContent = message;
}

async function ccApi(action, args = {}) {
  if (!ccState.token) throw new ClientApiError("会话已关闭", 401, "session_closed");
  const headers = {"Content-Type": "application/json", Authorization: "Bearer " + ccState.token};
  if (ccState.csrf) headers["X-OneMem-CSRF"] = ccState.csrf;
  let response;
  try {
    response = await fetch("/api/" + action, {
      method: "POST",
      headers,
      body: JSON.stringify(args),
      credentials: "omit",
    });
  } catch {
    throw new ClientApiError(
      "无法连接本机连接器，请确认原窗口仍在运行并重新打开完整链接。",
      0,
      "connector_unavailable",
    );
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch {}
  if (response.status === 401) {
    ccDeadSession();
    throw new ClientApiError("本机会话已关闭", 401, "session_closed");
  }
  if (!response.ok) {
    const message = payload && typeof payload.message === "string"
      ? payload.message
      : ({
        400: "请求参数无效，请检查格式和长度。",
        409: "操作未完成，请刷新状态后重试。",
        429: "操作过于频繁，请稍后重试。",
        503: "OneMem 服务或本机连接器暂不可用。",
      }[response.status] || "操作未完成，请稍后重试。");
    throw new ClientApiError(message, response.status, payload && payload.code);
  }
  return payload;
}

function ccClearPairTimer() {
  clearTimeout(ccState.pairTimer);
  ccState.pairTimer = null;
}

function ccClearGrantTimers() {
  ccState.grantSerial++;
  for (const timer of ccState.grantTimers.values()) clearTimeout(timer);
  ccState.grantTimers.clear();
}

function ccClearTrial() {
  ccState.trialSerial++;
  ccState.trialClient = "";
  const box = cc$("#ccTrialBox");
  box.replaceChildren();
  box.hidden = true;
}

function ccClearConfigPreview() {
  ccState.configSerial++;
  ccState.configPlan = null;
  cc$("#ccConfigPreview").replaceChildren();
  cc$("#ccConfigPreview").hidden = true;
  ccError("#ccConfigError", "");
}

function ccCurrentHostValue() {
  return cc$("#ccUrl").value.trim();
}

function ccShowRecheck() {
  const profile = ccState.status && ccState.status.profile;
  const wrap = cc$("#ccRecheckField");
  wrap.hidden = !profile
    || ccCurrentHostValue().replace(/\/+$/, "").toLowerCase() === profile.origin.toLowerCase();
  if (wrap.hidden) cc$("#ccRecheckAddress").checked = false;
}

function ccRenderProfile() {
  const status = ccState.status;
  const box = cc$("#ccProfile");
  box.replaceChildren();
  box.hidden = !status.profile;
  if (!status.profile) return;
  const profile = status.profile;
  box.append(
    ccEl("strong", "", status.registered ? "已登记到当前安装" : "已核对但尚未登记的安装"),
    ccEl("div", "", "主机标识 " + profile.installation_id),
    ccEl("div", "", "服务地址 " + profile.origin),
  );
  if (status.registered) {
    const active = (status.apps || []).filter(app => app.status === "active").length;
    box.append(ccEl("div", "", "设备：" + (profile.device_label || profile.device_id) + " · 有效授权 " + active + " 个"));
  }
}

function ccRenderHostControls() {
  const status = ccState.status;
  const discovered = ccState.discovered;
  const registered = !!(status && status.registered);
  cc$("#ccLabelField").hidden = registered;
  cc$("#ccHostResult").hidden = !discovered;
  cc$("#ccHostAckWrap").hidden = !discovered || registered;
  cc$("#ccPairBtn").hidden = !discovered || registered || !cc$("#ccPairBox").hidden;
  cc$("#ccConfirmAddressBtn").hidden = !discovered || !registered || !discovered.address_changed;
  cc$("#ccPairBtn").disabled = !discovered || !cc$("#ccHostConfirm").checked;
}

function ccRenderDiscovery(data) {
  ccState.discovered = data;
  const box = cc$("#ccHostResult");
  box.replaceChildren();
  const host = data.host;
  box.append(
    ccEl("h3", "", data.pinned ? (ccState.session.lab_origin ? "测试主机身份已核验" : "HTTPS 主机身份已核验") : "请核对可信端显示的主机标识"),
    ccEl("div", "cc-profile", "主机标识 " + host.installation_id),
    ccEl("div", "cc-app-meta",
      "服务地址 " + host.origin + " · 协议 " + host.protocol_version +
        (ccState.session.lab_origin ? " · 本机测试回环" : " · HTTPS 直连")),
  );
  if (data.address_changed) {
    box.append(ccEl("p", "warn", "服务地址已变化，但主机标识与原安装一致。请确认后继续使用原设备登记。"));
  }
  cc$("#ccHostConfirm").checked = false;
  box.hidden = false;
  ccRenderHostControls();
}

function ccRenderPairing(prompt) {
  ccState.discovered = {host: prompt.host, pinned: true, address_changed: false};
  cc$("#ccPairBox").hidden = false;
  cc$("#ccPairCode").textContent = prompt.user_code;
  cc$("#ccPairMeta").textContent = "请在可信端手动输入此短码并核对设备名称。请求到期："
    + ccTime(prompt.expires_at) + "。登记完成后设备仍为 0 个有效授权。";
  ccClearPairTimer();
  ccState.pairTimer = setTimeout(
    () => ccPollPairing(),
    Math.max(1, Number(prompt.interval) || 5) * 1000,
  );
  ccRenderHostControls();
}

function ccPairExpiredOrTerminal(error) {
  return [
    "pairing_denied", "pairing_expired", "pairing_cancelled",
    "pairing_consumed", "identity_changed",
  ].includes(error.code);
}

async function ccPollPairing() {
  if (ccState.pairPolling || !ccState.token) return;
  const serial = ccState.pairSerial;
  ccState.pairPolling = true;
  ccClearPairTimer();
  cc$("#ccPollPairBtn").disabled = true;
  ccError("#ccHostError", "");
  try {
    const result = await ccApi("client_poll_pairing");
    if (serial !== ccState.pairSerial || !ccState.token) return;
    if (result.status === "waiting") {
      cc$("#ccPairMeta").textContent = "仍在等待可信端确认。下一次核对将在 "
        + result.retry_after + " 秒后自动进行；请求到期：" + ccTime(result.expires_at) + "。";
      ccState.pairTimer = setTimeout(
        () => ccPollPairing(),
        Math.max(1, Number(result.retry_after) || 5) * 1000,
      );
    } else if (result.status === "registered") {
      ccState.pairSerial++;
      cc$("#ccPairBox").hidden = true;
      cc$("#ccPairCode").textContent = "";
      cc$("#ccPairMeta").textContent = "";
      ccNotice("设备已完成登记，目前为 0 个有效授权。下一步由每个应用单独申请只读权限。");
      ccClearTrial();
      ccClearConfigPreview();
      await ccRefreshStatus();
    }
  } catch (error) {
    if (serial !== ccState.pairSerial || !ccState.token) return;
    if (ccPairExpiredOrTerminal(error)) {
      ccState.pairSerial++;
      cc$("#ccPairBox").hidden = true;
      cc$("#ccPairCode").textContent = "";
      cc$("#ccPairMeta").textContent = "";
      ccNotice(error.message, true);
      await ccRefreshStatus();
    } else {
      ccError("#ccHostError", error.message);
    }
  } finally {
    ccState.pairPolling = false;
    cc$("#ccPollPairBtn").disabled = false;
  }
}

async function ccCancelPairing() {
  const serial = ++ccState.pairSerial;
  ccClearPairTimer();
  try {
    await ccApi("client_cancel_pairing");
    if (serial !== ccState.pairSerial || !ccState.token) return;
    cc$("#ccPairBox").hidden = true;
    cc$("#ccPairCode").textContent = "";
    ccNotice("本次配对已取消，没有登记设备。");
  } catch (error) {
    if (serial !== ccState.pairSerial || !ccState.token) return;
    if (ccPairExpiredOrTerminal(error)) {
      cc$("#ccPairBox").hidden = true;
      cc$("#ccPairCode").textContent = "";
      cc$("#ccPairMeta").textContent = "";
    }
    ccError("#ccHostError", error.message);
  }
  await ccRefreshStatus();
}

function ccStatusTag(text, tone = "") {
  return ccEl("span", "cc-status" + (tone ? " " + tone : ""), text);
}

function ccAppMetaLine(app) {
  if (!app) return "尚未申请读取权限。";
  const exp = app.expires_at ? " · 到期 " + ccTime(app.expires_at) : "";
  const aliases = app.connection_aliases && app.connection_aliases.length
    ? " · 连接别名 " + app.connection_aliases.join("、") : "";
  return "只读工作偏好" + exp + aliases;
}

function ccScheduleGrantPoll(requestId, seconds) {
  const old = ccState.grantTimers.get(requestId);
  if (old) clearTimeout(old);
  const timer = setTimeout(
    () => ccPollGrant(requestId),
    Math.max(1, Number(seconds) || 5) * 1000,
  );
  ccState.grantTimers.set(requestId, timer);
}

async function ccPollGrant(requestId) {
  const serial = ccState.grantSerial;
  const old = ccState.grantTimers.get(requestId);
  if (old) clearTimeout(old);
  ccState.grantTimers.delete(requestId);
  try {
    const result = await ccApi("client_poll_grant", {request_id: requestId});
    if (serial !== ccState.grantSerial || !ccState.token) return;
    if (result.status === "waiting") {
      ccScheduleGrantPoll(requestId, result.retry_after);
    } else if (result.status === "issued") {
      ccNotice(ccState.session.lab_origin ? "只读授权已领取，点击试读查看已批准的偏好。" : "只读授权已领取，可以试读或预览客户端配置。");
      ccClearTrial();
      await ccRefreshStatus();
    }
  } catch (error) {
    if (serial !== ccState.grantSerial || !ccState.token) return;
    ccNotice(error.message, true);
    await ccRefreshStatus();
  }
}

async function ccRequestGrant(client) {
  ccError("#ccHostError", "");
  ccNotice("");
  try {
    const request = await ccApi("client_request_grant", {client});
    ccNotice("已发送只读申请，等待可信端核对具体原文。请求到期："
      + ccTime(request.expires_at) + "。");
    await ccRefreshStatus();
    ccScheduleGrantPoll(request.request_id, request.interval);
  } catch (error) {
    ccNotice(error.message, true);
    await ccRefreshStatus();
  }
}

async function ccCancelGrant(requestId) {
  const old = ccState.grantTimers.get(requestId);
  if (old) clearTimeout(old);
  ccState.grantTimers.delete(requestId);
  try {
    await ccApi("client_cancel_grant", {request_id: requestId});
    ccNotice("等待中的读取申请已取消。");
  } catch (error) {
    ccNotice(error.message, true);
  }
  await ccRefreshStatus();
}

function ccTrialTone(status) {
  return status === "ready" ? "" : "wait";
}

async function ccTrial(client) {
  const serial = ++ccState.trialSerial;
  ccState.trialClient = client;
  const box = cc$("#ccTrialBox");
  box.hidden = false;
  box.replaceChildren(ccEl("p", "note", "正在通过新会话执行只读试读，旧结果已清空…"));
  ccError("#ccHostError", "");
  try {
    const result = await ccApi("client_trial", {client});
    if (serial !== ccState.trialSerial || !ccState.token) return;
    box.replaceChildren();
    const head = ccEl("div", "cc-trial-head");
    head.append(
      ccEl("h3", "", "只读试读"),
      ccStatusTag(
        ({ready: "试读完整", partial: "试读部分可用", empty: "没有选中条目", unavailable: "暂不可用"})[result.status]
          || "状态未知",
        ccTrialTone(result.status),
      ),
    );
    box.append(head, ccEl("p", "note", "只读试读 · 不代表 Agent 已加载或模型已采用。撤销后不会返回缓存内容。"));
    if (result.status === "unavailable") {
      box.append(ccEl("p", "warn", "记忆目标暂时不可用，本次没有返回任何正文。旧试读已清空，可在恢复后重试。"));
    } else {
      if (result.status === "partial") {
        box.append(ccEl("p", "warn", "部分条目未通过核验，已暂停发送；下面只显示本次通过的条目。"));
      }
      const items = ccEl("div", "cc-items");
      for (const item of result.items || []) {
        const row = ccEl("div", "cc-item");
        row.append(ccEl("small", "", item.key), ccEl("p", "", item.text));
        items.append(row);
      }
      if (!(result.items || []).length) {
        items.append(ccEl("p", "note", result.status === "empty"
          ? "当前没有选中可分享的条目。" : "本次没有可展示的条目。"));
      }
      box.append(items);
      if (result.coverage && result.coverage.reasons && result.coverage.reasons.length) {
        box.append(ccEl("p", "note", "未通过原因：" + result.coverage.reasons.map(reason => ({
          review_required: "需要重新核对",
          budget: "超出输出预算",
          verification_incomplete: "原文暂未完整核验",
        }[reason] || "部分内容未通过核验")).join("、")));
      }
    }
  } catch (error) {
    if (serial !== ccState.trialSerial || !ccState.token) return;
    box.replaceChildren(ccEl("p", "warn", error.message));
    await ccRefreshStatus();
  }
  if (ccState.session?.lab_origin && !box.hidden) box.scrollIntoView({block:"nearest"});
}

function ccInvalidateTrial(message) {
  ccState.trialSerial++;
  ccState.trialClient = "";
  const box = cc$("#ccTrialBox");
  box.hidden = false;
  box.replaceChildren(ccEl("p", "warn", message || "当前应用的授权已失效，旧试读内容已清空。"));
}

function ccRenderApps() {
  const status = ccState.status;
  const panel = cc$("#ccAppsPanel");
  panel.hidden = !status.registered;
  if (!status.registered) return;
  cc$("#ccDeviceStatus").textContent = "设备 " + (status.profile.device_label || status.profile.device_id)
    + " 已登记 · 以下应用共享这一设备登记，但各自申请和持有独立授权。";
  const list = cc$("#ccAppList");
  list.replaceChildren();
  const activeTrial = ccState.trialClient;
  let trialStillActive = false;
  for (const supported of status.supported_clients || []) {
    const client = supported.client;
    const app = (status.apps || []).find(item => item.app_instance_id === client);
    const pending = (status.pending_grants || []).find(item => item.app_instance_id === client);
    if (client === activeTrial && app && app.status === "active") trialStillActive = true;
    const card = ccEl("div", "cc-app-card");
    const head = ccEl("div", "cc-app-head");
    let tag;
    if (pending) tag = ccStatusTag("等待可信端批准", "wait");
    else if (app && app.status === "active") tag = ccStatusTag("已授权 · 只读");
    else if (app && app.status === "expired") tag = ccStatusTag("已过期", "off");
    else if (app && app.status === "authorization_required") tag = ccStatusTag("需要重新申请", "wait");
    else tag = ccStatusTag("未授权", "off");
    head.append(ccEl("strong", "", supported.label), tag);
    card.append(head);
    if (pending) {
      card.append(ccEl("div", "cc-app-meta",
        "申请等待可信端审批 · 到期 " + ccTime(pending.expires_at)));
      const actions = ccEl("div", "cc-app-actions");
      actions.append(
        ccBtn("刷新申请状态", "outline", () => ccPollGrant(pending.request_id)),
        ccBtn("取消申请", "outline danger", () => ccCancelGrant(pending.request_id)),
      );
      card.append(actions);
    } else if (app && app.status === "active") {
      card.append(ccEl("div", "cc-app-meta", ccAppMetaLine(app)));
      const actions = ccEl("div", "cc-app-actions");
      actions.append(ccBtn("试读", "outline", () => ccTrial(client)));
      if (!ccState.session.lab_origin) actions.append(ccBtn("预览并配置", "primary", () => ccFocusConfig(client)));
      card.append(actions);
    } else {
      card.append(ccEl("div", "cc-app-meta", app ? ccAppMetaLine(app) : "尚未申请读取权限。"));
      const actions = ccEl("div", "cc-app-actions");
      actions.append(ccBtn(app ? "重新申请" : "申请读取", "outline", () => ccRequestGrant(client)));
      card.append(actions);
    }
    list.append(card);
  }
  if (activeTrial && !trialStillActive) {
    ccInvalidateTrial("当前应用的授权已失效，旧试读内容已清空。");
  }
}

function ccRenderEvidence() {
  const counts = ccState.status.evidence_counts || {};
  const box = cc$("#ccEvidence");
  box.replaceChildren();
  for (const [key, label] of [
    ["app_requested", "应用已请求"],
    ["trial_succeeded", "试读成功"],
    ["config_applied", "配置成功"],
    ["model_adopted", "模型已采用"],
  ]) {
    const item = ccEl("div");
    item.append(ccEl("strong", "", String(Number(counts[key]) || 0)), ccEl("span", "", label));
    box.append(item);
  }
}

function ccRenderOrphans() {
  const orphans = ccState.status.orphans || [];
  const panel = cc$("#ccOrphanPanel");
  panel.hidden = !orphans.length;
  const list = cc$("#ccOrphans");
  list.replaceChildren();
  for (const orphan of orphans) {
    const item = ccEl("div", "cc-orphan");
    item.append(
      ccEl("strong", "", (orphan.app_label || orphan.app_instance_id) + " · 待可信端撤销"),
      ccEl("div", "", "授权 ID " + (orphan.grant_id || "未知") + " · 到期 " + ccTime(orphan.expires_at)),
      ccEl("div", "", "请到可信端「接入与采集 → 设备与访问」撤销此授权。"),
    );
    item.append(ccBtn("我已在可信端撤销，移除此提醒", "outline", async () => {
      try {
        await ccApi("client_clear_orphan", {grant_id: orphan.grant_id});
      } catch (error) {
        ccNotice(error.message, true);
      }
      await ccRefreshStatus();
    }));
    list.append(item);
  }
}

function ccFillConfigClients() {
  const select = cc$("#ccConfigClient");
  if (select.options.length || !ccState.status) return;
  for (const item of ccState.status.supported_clients || []) {
    select.add(new Option(item.label, item.client));
  }
}

function ccFocusConfig(client) {
  ccClearConfigPreview();
  const panel = cc$("#ccConfigPanel");
  panel.hidden = false;
  ccFillConfigClients();
  cc$("#ccConfigClient").value = client;
  cc$("#ccConfigAlias").value = "onemem-" + client;
  cc$("#ccConfigAlias").focus();
  panel.scrollIntoView({behavior: "smooth", block: "start"});
}

function ccFormatEntry(entry) {
  const safe = {command: entry.command, args: entry.args};
  if (entry.env && typeof entry.env === "object" && Object.keys(entry.env).length) {
    safe.env = entry.env;
  }
  return JSON.stringify(safe, null, 2);
}

function ccRenderConfigPreview(plan) {
  ccState.configPlan = plan;
  const box = cc$("#ccConfigPreview");
  box.replaceChildren();
  const stateLabel = plan.state === "replace" ? "替换同名 OneMem 远程连接"
    : plan.state === "configured" ? "该连接已经配置" : "新建远程连接";
  const head = ccEl("div", "cc-app-head");
  head.append(ccEl("h3", "", plan.label + " · " + stateLabel));
  box.append(head);
  const dl = ccEl("dl");
  for (const [name, value] of [
    ["配置文件", plan.file],
    ["连接别名", plan.name],
    ["作用范围", "该客户端的所有项目"],
    ["其他连接", plan.existing_count > 1 ? "保留现有条目，只更新此别名" : "当前没有其他条目"],
    ["本机采集", "不更改已有采集任务，不启动新采集"],
    ["备份", plan.backup ? "写入前会在同目录创建原配置备份（已检查不含常见密钥）" : "无需备份"],
  ]) {
    dl.append(ccEl("dt", "", name), ccEl("dd", "", value));
  }
  box.append(dl);
  box.append(ccEl("pre", "cc-entry", ccFormatEntry(plan.entry)));
  box.append(ccEl("div", "cc-impact",
    "配置影响：只为 " + plan.label + " 写入一个按需启动的本地连接别名。不会写入令牌、服务地址、数据库路径或模型设置，也不会新建或切换本机记忆库。"));
  if (plan.local_onemem_present) {
    box.append(ccEl("p", "note", "配置中还检测到已有的本机 OneMem 连接；它保持不变，本向导只新增或替换选中的远程别名。"));
  }
  if (plan.can_apply) {
    const actions = ccEl("div", "cc-actions");
    actions.append(
      ccBtn("取消并清理", "outline danger", () => ccCancelSetup(plan.client, plan.alias)),
      ccBtn("确认写入配置", "primary", () => ccCommitConfig(plan)),
    );
    box.append(actions);
  } else {
    box.append(ccEl("p", "note", "该客户端已经包含相同的连接条目，无需再次写入。"));
  }
  box.hidden = false;
}

async function ccPreviewConfig(event) {
  event.preventDefault();
  const serial = ++ccState.configSerial;
  ccState.configPlan = null;
  const box = cc$("#ccConfigPreview");
  box.replaceChildren();
  box.hidden = true;
  ccError("#ccConfigError", "");
  cc$("#ccPreviewBtn").disabled = true;
  const client = cc$("#ccConfigClient").value;
  const alias = cc$("#ccConfigAlias").value.trim();
  try {
    const plan = await ccApi("client_preview_config", {client, alias});
    if (serial !== ccState.configSerial || !ccState.token) return;
    ccRenderConfigPreview(plan);
  } catch (error) {
    if (serial !== ccState.configSerial || !ccState.token) return;
    box.replaceChildren();
    box.hidden = true;
    ccError("#ccConfigError", error.message);
    await ccRefreshStatus();
  } finally {
    cc$("#ccPreviewBtn").disabled = false;
  }
}

async function ccCommitConfig(plan) {
  const serial = ccState.configSerial;
  ccError("#ccConfigError", "");
  const confirm = cc$("#ccConfigPreview button.primary");
  if (confirm) confirm.disabled = true;
  try {
    const result = await ccApi("client_commit_config", {
      client: plan.client, alias: plan.alias, ticket: plan.ticket, confirm: true,
    });
    if (serial !== ccState.configSerial || !ccState.token) return;
    ccState.configPlan = null;
    const box = cc$("#ccConfigPreview");
    box.replaceChildren();
    box.append(
      ccEl("h3", "", "配置已写入 · " + result.label),
      ccEl("p", "", "配置位置：" + result.file),
      ccEl("p", "note", result.backup ? "原配置备份：" + result.backup : "本次没有覆盖原配置文件。"),
      ccEl("p", "note", "客户端下次启动该连接时，会按别名启动本地连接器并只调用受限的 memory_bootstrap。"),
    );
    box.hidden = false;
    ccNotice("配置成功已单独记录；这不等于试读成功，也不等于模型已经采用偏好。");
    await ccRefreshStatus();
  } catch (error) {
    if (serial !== ccState.configSerial || !ccState.token) return;
    ccClearConfigPreview();
    ccError("#ccConfigError", error.message);
    await ccRefreshStatus();
  }
}

async function ccCancelSetup(client, alias) {
  ccClearConfigPreview();
  try {
    const result = await ccApi("client_cancel_setup", {client, alias});
    if (result.orphan && result.orphan.grant_id) {
      ccNotice(
        "本机凭据已清除，配置未写入。服务器上的授权仍可能有效，请到可信端「设备与访问」撤销授权 "
        + result.orphan.grant_id + "。",
        true,
      );
    } else {
      ccNotice(result.message || "已取消本次配置。");
    }
    ccClearTrial();
  } catch (error) {
    ccError("#ccConfigError", error.message);
  }
  await ccRefreshStatus();
}

async function ccRefreshStatus() {
  if (!ccState.token) return null;
  let status;
  try {
    status = await ccApi("client_status");
  } catch (error) {
    if (ccState.token) ccNotice(error.message, true);
    return null;
  }
  ccState.status = status;
  cc$("#ccStorage").textContent = status.persistent_config_supported
    ? "受保护凭据存储可用" : "仅当前会话凭据 · 持久配置未支持";
  ccRenderProfile();
  if (!cc$("#ccUrl").value && status.profile) cc$("#ccUrl").value = status.profile.origin;
  if (status.profile && status.registered) {
    cc$("#ccDeviceLabel").value = status.profile.device_label || "";
  }
  ccShowRecheck();
  ccRenderHostControls();
  ccRenderApps();
  ccRenderEvidence();
  ccRenderOrphans();
  ccFillConfigClients();
  if (status.registered && !cc$("#ccPairBox").hidden) {
    ccState.pairSerial++;
    ccClearPairTimer();
    cc$("#ccPairBox").hidden = true;
    cc$("#ccPairCode").textContent = "";
    cc$("#ccPairMeta").textContent = "";
  }
  const activeClients = (status.apps || []).filter(app => app.status === "active");
  if (ccState.configPlan && !activeClients.some(app => app.app_instance_id === ccState.configPlan.client)) {
    ccClearConfigPreview();
  }
  if (status.registered) {
    cc$("#ccConfigPanel").hidden = !!ccState.session.lab_origin || !activeClients.length;
    cc$("#ccEvidencePanel").hidden = false;
  } else {
    cc$("#ccConfigPanel").hidden = true;
    cc$("#ccEvidencePanel").hidden = true;
  }
  ccClearGrantTimers();
  for (const pending of status.pending_grants || []) {
    ccScheduleGrantPoll(pending.request_id, 5);
  }
  return status;
}

async function ccDiscoverHost(event) {
  event.preventDefault();
  const serial = ++ccState.discoverSerial;
  ccError("#ccHostError", "");
  ccNotice("");
  if (!cc$("#ccPairBox").hidden) {
    ccError("#ccHostError", "请先完成或取消当前配对请求。");
    return;
  }
  ccState.discovered = null;
  cc$("#ccHostResult").hidden = true;
  ccClearPairTimer();
  const url = ccCurrentHostValue();
  if (!url) {
    ccError("#ccHostError", "请填写已有 OneMem 服务的 HTTPS 地址。");
    return;
  }
  cc$("#ccDiscoverBtn").disabled = true;
  try {
    const data = await ccApi("client_discover", {
      url,
      recheck_address: !!cc$("#ccRecheckAddress").checked,
    });
    if (serial !== ccState.discoverSerial || !ccState.token) return;
    ccRenderDiscovery(data);
  } catch (error) {
    if (serial !== ccState.discoverSerial || !ccState.token) return;
    ccError("#ccHostError", error.message);
    ccRenderHostControls();
  } finally {
    if (serial === ccState.discoverSerial) cc$("#ccDiscoverBtn").disabled = false;
  }
}

async function ccStartPairing() {
  const discovered = ccState.discovered;
  if (!discovered || !cc$("#ccHostConfirm").checked) return;
  const serial = ++ccState.pairSerial;
  ccError("#ccHostError", "");
  cc$("#ccPairBtn").disabled = true;
  try {
    const prompt = await ccApi("client_pair", {
      url: ccCurrentHostValue(),
      device_label: cc$("#ccDeviceLabel").value.trim(),
      expected_installation_id: discovered.host.installation_id,
      recheck_address: !!cc$("#ccRecheckAddress").checked,
    });
    if (serial !== ccState.pairSerial || !ccState.token) return;
    ccRenderPairing(prompt);
    ccNotice("请只在自己的可信端核对短码。短码单次有效，登记完成后仍是无读取权限的设备。");
  } catch (error) {
    if (serial !== ccState.pairSerial || !ccState.token) return;
    ccError("#ccHostError", error.message);
  } finally {
    ccRenderHostControls();
  }
}

async function ccConfirmAddress() {
  const status = ccState.status;
  const discovered = ccState.discovered;
  if (!status || !status.profile || !discovered) return;
  ccError("#ccHostError", "");
  try {
    await ccApi("client_confirm_address", {
      url: ccCurrentHostValue(),
      expected_installation_id: status.profile.installation_id,
      recheck_address: true,
    });
    ccNotice("已确认新地址属于原来的主机标识，设备与授权继续沿用。");
    ccState.discovered = null;
    cc$("#ccHostResult").hidden = true;
    cc$("#ccRecheckAddress").checked = false;
    await ccRefreshStatus();
  } catch (error) {
    ccError("#ccHostError", error.message);
  }
}

async function ccStart() {
  const fragment = location.hash.slice(1);
  history.replaceState(null, "", "/");
  ccState.token = fragment || sessionStorage.getItem("onemem-connector-session");
  if (!ccState.token) {
    cc$("#ccGate").textContent = "请使用本机连接器打开的完整链接。";
    return;
  }
  try {
    const session = await ccApi("client_session");
    ccState.csrf = session.csrf;
    ccState.session = session;
    if (session.lab_origin) {
      const local = session.lab_origin === "https://sqlite.invalid";
      const source = local ? "临时 SQLite" : "模拟 WeKnora";
      document.documentElement.dataset.backend = local ? "sqlite" : "weknora";
      document.title = "新设备 · " + source;
      cc$(".cc-intro h1").textContent = "新设备接入测试 · " + source;
      cc$(".cc-intro .note").textContent = "仅使用本机示例数据，不连接外部服务。核对主机标识并获取短码后，请在「测试主机」页登记设备并审批应用。";
      cc$("#ccUrl").value = session.lab_origin;
      cc$("#ccUrl").readOnly = true;
      cc$("#ccUrl").parentElement.firstChild.textContent = "本机测试地址（已锁定）";
      cc$("#ccAppList").before(cc$("#ccTrialBox"));
      cc$("#ccDiscoverBtn").textContent = "核对测试主机";
      cc$("#ccPairBox h3").textContent = "请在「测试主机」页的设备登记区输入短码";
    }
    try {
      sessionStorage.setItem("onemem-connector-session", ccState.token);
    } catch {}
    cc$("#ccGate").hidden = true;
    cc$("#ccApp").hidden = false;
    cc$("#ccHostTag").textContent = "别名 " + session.alias;
    ccFillConfigClients();
    await ccRefreshStatus();
  } catch (error) {
    if (ccState.token) ccDeadSession(error.message);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  cc$("#ccHostForm").onsubmit = ccDiscoverHost;
  cc$("#ccConfigForm").onsubmit = ccPreviewConfig;
  cc$("#ccUrl").addEventListener("input", ccShowRecheck);
  cc$("#ccRecheckAddress").addEventListener("change", () => {
    ccState.discovered = null;
    ccRenderHostControls();
  });
  cc$("#ccHostConfirm").addEventListener("change", ccRenderHostControls);
  cc$("#ccPairBtn").onclick = ccStartPairing;
  cc$("#ccConfirmAddressBtn").onclick = ccConfirmAddress;
  cc$("#ccPollPairBtn").onclick = ccPollPairing;
  cc$("#ccCancelPairBtn").onclick = ccCancelPairing;
  cc$("#ccConfigClient").addEventListener("change", () => {
    cc$("#ccConfigAlias").value = "onemem-" + cc$("#ccConfigClient").value;
    ccClearConfigPreview();
  });
  cc$("#ccConfigAlias").addEventListener("input", ccClearConfigPreview);
  ccStart();
});
