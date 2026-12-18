"use strict";
const state = {session:null};
const token = location.hash.slice(1) || sessionStorage.getItem("lab-owner");
history.replaceState(null, "", "/");
const note = document.querySelector("#instructions");
let timer;
function icon(name) {
  const node = document.createElement("span");
  node.textContent = name === "close" ? "×" : name === "refresh" ? "↻" : "";
  node.setAttribute("aria-hidden", "true");
  return node;
}
function toast(text) {
  const box = document.querySelector("#toast");
  box.textContent = text;
  box.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => {box.hidden = true}, 3200);
}
async function api(action, params = {}) {
  const headers = {"Content-Type":"application/json", Authorization:"Bearer " + token};
  if (state.session) headers["X-OneMem-CSRF"] = state.session.csrf;
  const response = await fetch("/api/" + action, {
    method:"POST", headers, credentials:"omit", body:JSON.stringify(params),
  });
  const data = await response.json();
  if (!response.ok) throw Error(data.message || "会话不可用，请从桌面测试入口重新打开主机。");
  return data;
}
async function start() {
  state.session = await api("session");
  sessionStorage.setItem("lab-owner", token);
  const local = state.session.local;
  document.documentElement.dataset.backend = local ? "sqlite" : "weknora";
  const source = local ? "临时 SQLite" : "模拟 WeKnora";
  document.title = "测试主机 · " + source;
  document.querySelector("#source").textContent = source;
  note.textContent = "仅用示例偏好。请先在「新设备」页核对主机并获取短码，在下方登记。收到应用申请后点「刷新」审批，领取后展开设备即可撤销。";
  MC_METHOD_LABELS["https-direct"] = "本机测试回环";
  memoryConnectMount(document.querySelector("#connections"));
}
start().catch(() => {note.textContent = "无法连接测试主机，请从桌面应用重新打开。"});
