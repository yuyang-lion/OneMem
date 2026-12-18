"use strict";
const $ = q => document.querySelector(q);
const paths = {
  edit:"M14 5l5 5M4 16L17 3l4 4L8 20l-5 1z",
  right:"M9 5l7 7-7 7",
  more:"M5 12h.5m6.25 0h.5m6.25 0h.5",
  plug:"M8 3v5m8-5v5M5 8h14v3a7 7 0 0 1-14 0zM12 18v4",
  graph:"M8 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0M22 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0M15 18a3 3 0 1 1-6 0 3 3 0 1 1 6 0M8 6h8M6.5 9l4 6m3 0 4-6",
  timeline:"M6 3v2m0 4v6m0 4v2M8 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M8 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0M12 7h9m-9 10h6",
  chat:"M6 4h12q3 0 3 3v8q0 3-3 3H9l-6 4V7q0-3 3-3M8 9h8m-8 4h5",
  upload:"M12 15V3m-5 5 5-5 5 5M4 14v6h16v-6",
  plus:"M12 5v14M5 12h14",
  archive:"M3 4h18v5H3zM5 9v11h14V9m-9 4h4",
  tasks:"M9 5h12M9 12h12M9 19h12M2 5l1 1 2-2M2 12l1 1 2-2M2 19l1 1 2-2",
  stack:"M3 7l9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5 9-5",
  spark:"M10 4l2.4 6.5L19 13l-6.6 2.5L10 22l-2.5-6.5L1 13l6.5-2.5zM19 2v6M16 5h6",
  scan:"M3 8V4h5m8 0h5v4M3 16v4h5m9 0h4v-4M15 11a4 4 0 1 1-8 0 4 4 0 1 1 8 0m-1 3 3 3",
  folder:"M3 6q0-2 2-2h5l2 3h7q2 0 2 2v9q0 2-2 2H5q-2 0-2-2z",
  lock:"M7 10V7a5 5 0 0 1 10 0v3M5 10h14v11H5zM12 14v3",
  refresh:"M20 10a8 8 0 1 0-2 8M20 4v6h-6",
  search:"M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0M15 15l6 6",
  book:"M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
  close:"M6 6l12 12M6 18L18 6",left:"M10 5l-7 7 7 7M3 12h18",down:"M6 9l6 6 6-6",
  profile:"M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 0 1 16 0",
  preference:"M12 21 3 12C-2 5 7 0 12 7c5-7 14-2 9 5Z",
  habit:"M13 3a9 9 0 1 1-9 5M3 3v6h6M12 8v5l3 2",
  decision:"M12 2l10 10-10 10L2 12zM8 12l3 3 5-6",
  project:"M3 5h7l2 3h9v12H3zM3 12h18",
  playbook:"M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h3",
  exit:"M10 4H4v16h6m-1-8h12m-5-5 5 5-5 5",
  copy:"M9 9h12v12H9zM5 15H3V3h12v2",check:"M4 12l5 5 11-11",
  grid:"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
};
function icon(name, size=18) {
  const ns="http://www.w3.org/2000/svg", svg=document.createElementNS(ns,"svg");
  const p=document.createElementNS(ns,"path");
  for(const [k,v] of Object.entries({width:size,height:size,viewBox:"0 0 24 24",fill:"none",
    stroke:"currentColor","stroke-width":1.75,"stroke-linecap":"round","stroke-linejoin":"round","aria-hidden":true})) svg.setAttribute(k,v);
  p.setAttribute("d",paths[name]); svg.append(p); return svg;
}
const el=(tag,cls="",text="")=>{const node=document.createElement(tag);node.className=cls;node.textContent=text;return node};
function button(text,cls,click){const b=el("button",cls,text);b.type="button";b.onclick=click;return b}
function empty(title,subtitle="",symbol="stack"){
  const box=el("div","empty");box.append(icon(symbol,32),el("h3","",title),el("p","note",subtitle));return box;
}
document.querySelectorAll("[data-icon]").forEach(n=>n.prepend(icon(n.dataset.icon, n.classList.contains("readonly")?14:18)));
const types={profile:"个人画像",preference:"个人偏好",habit:"习惯",decision:"架构决策",project:"项目信息",playbook:"操作流程"};
const levels=["L0","L1","L1","L2","L3","L4"];
const labels={capture:"接入与采集",memories:"我的记忆",review:"整理建议",search:"检索测试",brief:"项目简报",archives:"已归档",operations:"任务与备份",graph:"记忆关系图",timeline:"决策时间线",history:"历史对话"};
const state={page:"memories",type:"",scope:"",session:null,request:0,read:0};
const list=$("#list"), detail=$("#detail"), query=$("#query"), panes=$("#panes");
const projectName=s=>s==="global"?"全局记忆":s?(projectNames.get(s)||s):"全部范围";
const title=r=>r.title.replace(/^\[L[0-4]-\w+\]\s+(?:\d{4}-\d\d-\d\d\s+)?/,"");
const shortTime=r=>r.updated_at?.slice(0,10)||"日期未知";
const modes=$("#modes"), launchKey="one-desktop", sessionKey="one-session";
const fragment=location.hash.slice(1);
history.replaceState(null,"","/");
// Reopening the app can send the launch fragment to an already open tab.
window.addEventListener("hashchange",()=>{
  if(/^#(?:desktop\.)?[a-zA-Z0-9_-]{43}$/.test(location.hash))location.reload();
});
if(fragment){
  for(const key of [launchKey,sessionKey,"one-return","project-view"])sessionStorage.removeItem(key);
  if(fragment.startsWith("desktop."))sessionStorage.setItem(launchKey,fragment);
}
let launcher=sessionStorage.getItem(launchKey), launchCsrf=null;
let token=launcher?sessionStorage.getItem(sessionKey):fragment||sessionStorage.getItem(sessionKey);
let choosing=false,expiry;
let hasLab=false;
$("#modeBrand").prepend($(".brand svg").cloneNode(true));
for(const id of ["#modeRead","#modeWrite"])$(id).append(icon("right",16));

function theme(info){
  const backend=info.local?"SQLite":"WeKnora";
  document.documentElement.dataset.backend=backend.toLowerCase();
  document.title="OneMem · "+backend+" · 记忆管理";
  $("#backend").textContent=info.local?"SQLite · 本地":backend;
  $("#modeBackend").textContent=backend;
}
function showModes(info){
  const first=!state.session;
  modes.classList.toggle("launch",first);
  $("#modeTitle").textContent=first?"选择管理模式":launcher?"切换管理模式":info.readonly?"当前为只读模式":"当前为可写模式";
  $("#modeNote").textContent=info.locked?"已锁定项目。切换模式不会改变项目访问范围。":
    first?"回车默认只读，进入后可在右上角切换。":
    launcher?"切换后会保留当前项目，旧会话和未提交的预览将失效。":
    "此链接的权限已固定。要更换模式，请重新打开 OneMem 应用。";
  $("#writeHint").textContent=info.locked?"管理已授权项目的记忆":
    info.archive?"新建项目、编辑记忆、接入客户端":"新建项目与记忆。编辑需配置归档库";
  for(const [id,read] of [["#modeRead",true],["#modeWrite",false]]){
    const item=$(id),current=!first&&info.readonly===read;
    item.hidden=!launcher&&!current;
    item.disabled=current;
    if(current)item.setAttribute("aria-current","true");
    else item.removeAttribute("aria-current");
    item.lastElementChild.replaceWith(icon(current?"check":"right",16));
  }
  $("#modeCancel").hidden=first;
  $("#labEntry").hidden=!hasLab||!launcher||info.locked;
  $("#labSource").textContent=info.local?"临时 SQLite · 不触碰个人记忆":"模拟 WeKnora · 不连接真实知识库";
  $("#modeCancel").textContent=launcher?"取消":"知道了";
  $("#modeStatus").textContent=launcher?(first?"仅限本机 · 会话有效期 1 小时":"当前为"+(info.readonly?"只读模式":"可写模式")):
    (info.readonly?"命令行可用 --console-write 打开可写页。":"命令行可用 --console 打开只读页。");
  modes.showModal();
  if(first)$("#modeRead").focus();
  else $("#modeCancel").focus();
}
$("#labStart").onclick=async()=>{
  const start=$("#labStart");
  start.disabled=true;
  $("#modeStatus").textContent="正在准备临时测试环境…";
  try{
    const links=await api("mode",{mode:"lab"},true);
    for(const role of ["owner","client"]){
      const url=new URL(links[role]);
      if(url.protocol!=="http:"||url.hostname!=="127.0.0.1"||!url.port)throw Error();
      $("#lab-"+role).href=url.href;
    }
    start.hidden=true;
    $("#labLinks").hidden=false;
    $("#modeStatus").textContent="测试数据随应用退出清除，链接请勿分享";
  }catch{
    $("#modeStatus").textContent="测试环境未能启动，请重新打开应用。";
  }finally{start.disabled=false}
};
async function chooseMode(mode){
  if(choosing||!launcher)return;
  choosing=true;
  $("#modeStatus").textContent="正在切换…";
  try{
    const result=await api("mode",{mode},true);
    if(mode==="exit"){logout();return}
    if(!launcher)return;
    if(state.session)sessionStorage.setItem("one-return",JSON.stringify({scope:state.scope,page:state.page}));
    sessionStorage.removeItem("project-view");
    sessionStorage.setItem(sessionKey,result.token);
    if(!state.session){
      token=result.token;
      launchCsrf=result.csrf;
      choosing=false;
      modes.close();
      $("#gate").hidden=false;
      await start();
    }else location.reload();
  }catch(err){
    choosing=false;
    $("#modeStatus").textContent="未能切换，请刷新或重新打开 OneMem。";
    if(mode==="exit")logout();
  }
}
modes.oncancel=e=>{if(!state.session||choosing)e.preventDefault()};
$("#modeCancel").onclick=()=>{if(!choosing)modes.close()};
$("#modeRead").onclick=()=>chooseMode("read");
$("#modeWrite").onclick=()=>chooseMode("write");
$(".readonly").onclick=()=>showModes(state.session);
$("#modeHint").onclick=()=>{projectPicker.close();showModes(state.session)};
function logout(){
  stopCapture();if(typeof stopMemoryConnect==="function")stopMemoryConnect();
  clearSelection();state.session=null;state.events=[];state.messages=[];$("#lastImport").replaceChildren();
  clearTimeout(expiry);modes.close();launcher=launchCsrf=token=null;
  for(const key of [sessionKey,launchKey,"one-return"])sessionStorage.removeItem(key);
  state.request++;state.read++;
  $("#manage").close();$("#manage").replaceChildren();$("#maintenance").replaceChildren();$("#toast").hidden=true;
  resetProjects();$("#app").hidden=true;list.replaceChildren();detail.replaceChildren();
  $("#gate").hidden=false;$("#gate").replaceChildren(empty("会话已关闭","请双击 OneMem 重新选择模式。命令行用户请使用新的完整链接。","lock"));
}
async function api(action,args={},control=false){
  const csrf=control?launchCsrf:state.session?.csrf;
  const response=await fetch("/api/"+action,{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+(control?launcher:token),...(csrf?{"X-OneMem-CSRF":csrf}:{})},
    body:JSON.stringify(args),credentials:"omit"});
  if(response.status===401){if(!choosing||control)logout();throw Error("会话已过期")}
  if(response.status===409)throw Error((await response.json()).message);
  if(!response.ok){
    let message="";
    if([403,429,503].includes(response.status)){
      try{
        const detail=await response.json();
        if(detail&&typeof detail.message==="string"&&detail.message.length<=240)message=detail.message;
      }catch{}
    }
    const fallback={403:"当前会话无权查看此范围",400:"请求无效，请检查范围、格式和长度",413:action.startsWith("import_")?"导入请求超过 16 MiB，请使用命令行导入":"草稿请求超过 256 KiB，请缩短内容"}[response.status]||
      (action.startsWith("connect_")?"记忆目标或服务暂不可用；已有授权仍保留，请稍后重试。":"暂时无法读取数据，请检查服务连接");
    throw Error(message||fallback);
  }
  return action==="download"?response.blob():response.json();
}
function chip(r){
  const tag=el("span","chip "+r.type,types[r.type]);tag.prepend(icon(r.type,14));return tag;
}
function notice(text,warn=false){$("#notice").textContent=text;$("#notice").classList.toggle("warn",warn)}
$("#exit").onclick=()=>launcher?chooseMode("exit"):logout();
$("#back").onclick=()=>panes.classList.remove("reading");
$("#refresh").onclick=()=>run();
$("#brief").onclick=()=>navigate(state.page==="brief"?"memories":"brief");
document.querySelectorAll("[data-page]").forEach(b=>b.onclick=()=>navigate(b.dataset.page));
let timer;
$("#queryForm").onsubmit=e=>{e.preventDefault();clearTimeout(timer);run()};
query.oninput=()=>{
  clearTimeout(timer);
  if(["memories","graph","history"].includes(state.page))timer=setTimeout(()=>run(),270);
};
document.addEventListener("keydown",e=>{
  if(modes.open||$("#app").hidden||!$("#popover").hidden||$("#manage").open||e.target.tagName==="INPUT")return;
  if(e.key==="/"&&!$("#queryForm").hidden){e.preventDefault();query.focus()}
  if(e.key==="Escape")panes.classList.remove("reading");
});
function navigate(page){
  clearTimeout(timer);
  if((!state.scope&&!["memories","capture"].includes(page))||(page==="history"&&state.scope==="global")){chooser(page);return}
  clearSelection();stopCapture();
  state.page=page;state.type="";query.value="";
  const search=page==="search", memories=page==="memories";
  $("h1").textContent=memories&&!state.session.local?"项目记忆":labels[page];
  document.querySelectorAll("[data-page]").forEach(b=>b.classList.toggle("active",b.dataset.page===(page==="brief"?"memories":page)));
  $("#maintenance").hidden=!["operations","capture"].includes(page);panes.hidden=!$("#maintenance").hidden;
  $("#importHistory").hidden=page!=="history"||state.session.readonly||!state.session.history;
  $("#importHistory").onclick=importDialog;
  $("#create").hidden=!memories||state.session.readonly;
  $("#filters").hidden=!memories&&!search;
  projectHeader();
  $("#brief").hidden=!state.scope||state.scope==="global"||(!memories&&page!=="brief");
  $("#brief").replaceChildren(icon(page==="brief"?"left":"book",16),page==="brief"?"记忆列表":"项目简报");
  $("#queryForm").hidden=!memories&&!search&&page!=="graph"&&page!=="history";
  $("#limit").hidden=$("#submit").hidden=!search;
  $("#options").hidden=!search||state.session.local;
  query.placeholder=page==="history"?"在历史库中搜索标题或消息":page==="graph"?"搜索起点记忆":search?"输入想要找回的内容或任务":"搜索标题或正文";
  query.required=search;
  run();
}
function markTypes(){
  $("#types").replaceChildren();
  for(const [i,name] of ["",...Object.keys(types)].entries()){
    const b=button(types[name]||"全部类型",name,()=>{state.type=name;run()});
    b.prepend(icon(name||"grid",16));
    if(name)b.append(el("small","",levels[i-1]));
    b.classList.toggle("active",state.type===name);$("#types").append(b);
  }
}
function copyButton(value,label="复制"){
  const b=button(label,"copy",async()=>{
    try{await navigator.clipboard.writeText(value);b.textContent="已复制"}
    catch{b.textContent="请手动复制"}
    setTimeout(()=>b.replaceChildren(icon("copy",14),label),1800);
  });
  b.prepend(icon("copy",14));return b;
}
function proof(r){
  const box=el("div","proof");box.append(el("h4","","来源与版本"));
  for(const [label,value] of [["来源 ID",r.doc_id],["原文版本",r.revision]]){
    const row=el("div","row"), code=el("code","",value.length>23?value.slice(0,18)+"…":value);
    code.title=value;row.append(label,code,copyButton(value));box.append(row);
  }
  return box;
}
async function source(r,box,serial){
  const status=el("div","note","正在核对原文…"),content=el("div","body"),tabs=el("div","tabs");
  box.replaceChildren(status);
  let text="",raw=false;
  function render(){
    const start=text.indexOf("\n\n",text.indexOf("\n\n")+2);
    content.className=raw?"raw":"body";
    content.textContent=raw?text:start<0?"":text.slice(start+2).trim();
    tabs.replaceChildren(button("正文",raw?"":"active",()=>{raw=false;render()}),
      button("原始 Markdown",raw?"active":"",()=>{raw=true;render()}),copyButton(content.textContent,"复制"));
  }
  async function load(offset=0){
    status.textContent="正在核对原文…";
    try{
      const data=await api("source",{scope:r.scope,doc_id:r.doc_id,revision:r.revision,offset});
      if(serial!==state.read)return;
      if(data.status!=="ready"){
        const changed=data.status==="changed";
        box.replaceChildren(empty(changed?"原文已更新":data.status==="not_found"?"记录已移出当前范围":"原文暂不可用","请重新加载列表后核对。","refresh"),
          button("重新加载","outline",()=>run()));return;
      }
      text+=data.content;render();
      status.replaceChildren();
      if(data.next_offset!==null)status.append(button("继续读取","outline",()=>load(data.next_offset)));
      box.replaceChildren(tabs,content,status,proof(r));
    }catch{status.replaceChildren(button("读取失败，重试","outline",()=>load(offset)))}
  }
  await load();
}
function show(entry,b,manual){
  const serial=++state.read;
  if(manual)panes.classList.add("reading");
  list.querySelectorAll(".active").forEach(n=>n.classList.remove("active"));b.classList.add("active");
  detail.replaceChildren();$("article").scrollTop=0;
  if(state.page==="graph"){showGraph(entry.record,serial);return}
  if(state.page==="history"){showMessage(entry.record,serial);return}
  if(state.page==="timeline"){showDecision(entry.record,serial);return}
  if(entry.group){
    detail.append(el("h2","",entry.reason),el("p","note",entry.evidence||"请核对原文，相似记录可能表达不同的决策。"));
    if(!state.session.readonly&&state.session.archive)
      detail.append(button("合并这组记忆","outline",()=>editMemory(entry.group)));
    const grid=el("div","compare");detail.append(grid);
    for(const record of entry.group){
      const section=el("section"),box=el("div");
      section.append(chip(record),el("h3","",title(record)),box);grid.append(section);source(record,box,serial);
    }
    return;
  }
  const r=entry.record,row=el("div","row"),meta=el("div","row meta"),box=el("div");
  row.append(chip(r));
  if(r.archive_id){showArchived(r,serial);return}
  if(!state.session.readonly&&(state.session.archive||state.page==="memories")){
    row.append(el("div","grow"));
    const change=operation=>preview({operation,scope:r.scope,sources:{[r.doc_id]:r.revision}});
    if(state.session.archive){
      if(state.page==="memories")row.append(mergeChoice(r));
      row.append(button("编辑","outline",()=>editMemory([r])),button("归档","outline",()=>change("archive")));
    }
    if(state.page==="memories")row.append(button("删除","outline danger",()=>change("delete")));
  }
  if(r.needs_review||state.page==="review")row.append(el("span","warn","待核对"));
  meta.append(icon("folder",15),el("span","",projectName(r.scope)),el("span","","·"),el("span","",shortTime(r)+" 更新"));
  detail.append(row,el("h2","",title(r)),meta);
  if(entry.reason)detail.append(el("p","note",entry.reason));
  if(entry.section)detail.append(el("p","note",r.excerpt));
  if(!state.session.readonly&&!state.session.archive)detail.append(el("p","note","配置独立归档库后可编辑、合并和归档。"));
  detail.append(box);source(r,box,serial);
}
function appendEntry(entry){
  const r=entry.record||entry.group[0];
  const b=button("","item",()=>show(entry,b,true)),row=el("div","row");
  if(entry.rank)row.append(el("b","","#"+entry.rank));
  if(state.page==="history")row.append(el("span","tag",roleName(r.role)||"对话片段"));
  else row.append(chip(r));
  if(!state.scope)row.append(el("span","range",projectName(r.scope)));
  row.append(el("time","",entry.group?entry.group.length+" 条":shortTime(r)));
  const subtitle=entry.group?entry.group.map(title).join(" · "):entry.reason||r.excerpt||r.content;
  b.append(row,el("strong","",(entry.section?entry.section+" · ":"")+title(r)),el("p","",subtitle));
  if(entry.group)b.querySelector("strong").textContent=entry.reason;
  if(state.page==="timeline"){
    b.classList.add("event");
    row.replaceChildren(el("span",r.archive_id?"note":"tag",r.archive_id?"已归档":"活跃"),el("time","",shortTime(r)));
    if(r.parent) b.querySelector("p").textContent="替代 · "+title(r.parent);
  }
  if(state.page==="history")b.querySelector("strong").textContent=messageName(r);
  list.append(b);state.count++;
  if(state.count===1&&!matchMedia("(max-width:780px)").matches)show(entry,b,false);
}
function review(data){
  const records=new Map([...data.records,...data.comparison_records].map(r=>[r.doc_id,r]));
  const reasons={same_text:"正文相同",shared_tag:"标签相同",shared_title_phrase:"标题相似"};
  for(const group of data.merge_candidates){
    appendEntry({group:group.doc_ids.map(id=>records.get(id)),reason:reasons[group.reason],
      evidence:group.reason==="same_text"?"忽略大小写和多余空白后，正文一致。":"共同内容 · "+group.evidence});
  }
  for(const item of [...data.archive_candidates,...data.stale_for_review,...data.other_for_review]){
    const reason=item.days_since_update!==undefined?item.days_since_update+" 天未更新":
      item.reason==="explicit_supersedes"?"已有后续记录替代":item.reason==="explicit_lifecycle_tag"?"归档候选 · "+item.evidence.join("、"):"更新日期需要核对";
    appendEntry({record:records.get(item.doc_id),reason});
  }
  state.examined+=data.scan.matching_scope;
  state.partial ||= !data.comparison.complete||!!data.issue;
  notice("已检查本范围 "+state.examined+" 条 · "+(data.complete?"目录扫描结束":"目录扫描未完成")+" · "+
    (state.partial?"跨页比较覆盖不完整":data.complete?"已完成比较":"已扫描部分比较完成")+(data.issue?" · 读取异常，请重新加载":""),state.partial);
}
function diagnostics(data){
  const status={ready:"已完成",partial:"部分结果",unavailable:"不可用",empty:"无结果",no_candidates:"无候选",no_matches:"未命中"};
  const parts=[data.scan.complete?"覆盖完整":"覆盖不完整"];
  const reasons={deadline:"读取超时",detail_limit:"原文读取数量受限",scan_limit:"达到扫描上限",catalog_changed:"目录已变化",
    semantic_recall_incomplete:"语义召回不完整",document_read_failed:"原文读取失败",original_unverified:"未能核验原文",
    source_changed_or_unverified:"来源已变化或无法核验",no_model:"未配置模型",model_error:"模型出错",disabled:"未开启",
    model_unavailable:"模型不可用",unconfirmed:"模型执行未确认",request_failed:"请求失败",all_below_threshold:"低于阈值"};
  if(data.scan.reason)parts.push(reasons[data.scan.reason]||data.scan.reason);
  if(state.page==="search"){
    parts.unshift(state.session.local?"本地词法检索":"项目检索");
    if(data.recall)parts.push(({semantic:"语义召回",keyword:"关键词召回",hybrid:"混合召回"})[data.recall.mode]+" · "+status[data.recall.status]);
    if(data.rerank)parts.push("重排"+(data.rerank.ranked?"已应用 "+data.rerank.ranked+" 条":"未应用，保留基础排序")+" · "+(reasons[data.rerank.reason]||data.rerank.reason||status[data.rerank.status]));
  }
  notice(parts.join("　/　"),!data.scan.complete||data.rerank&&data.rerank.status!=="ready");
}
function summary(){
  const caption={review:"项建议",memories:"条记忆",search:"条结果",brief:"条依据",archives:"条归档",operations:"项任务",graph:"个可选起点",timeline:"条决策记录",history:"个对话片段"};
  $("#summary").replaceChildren("已加载 "+state.count+" "+caption[state.page],
    el("span","",state.page==="memories"?"最近更新":state.page==="search"?"返回顺序":""));
}
async function run(more=false){
  const id=++state.request,page=state.page;
  if(!more){
    state.events=[];state.messages=[];$("#lastImport").hidden=true;$("#lastImport").replaceChildren();
    state.read++;state.cursor=null;state.count=0;state.partial=false;state.examined=0;
    panes.classList.remove("reading","blank");$("#catalog").scrollTop=0;markTypes();
    list.replaceChildren();detail.replaceChildren(empty("选择一条记忆","在这里核对原文和版本。"));
    notice("");summary();
  }
  $("#more").hidden=true;
  const args={scope:state.scope};
  if(page==="history"&&!state.session.history){
    list.append(empty("尚未配置历史库","请先设置独立的历史存储。","chat"));
    detail.replaceChildren(empty("历史对话单独存储",state.session.local?"请检查 MEMORY_HISTORY_DB_PATH 是否与活跃库冲突。":"请设置独立的 WEKNORA_HISTORY_KB_ID，不能使用活跃库或归档库。","lock"));return;
  }
  if(["search","memories","graph","history"].includes(page)){
    if(state.type)args.type=state.type;
    if(query.value.trim())args.query=query.value.trim();
  }
  if(page==="search"){
    if(!args.query){
      list.replaceChildren(empty("等待检索","输入任务后按回车。","search"));
      detail.replaceChildren(empty("测试当前项目的召回结果","使用与 MCP 相同的参数，查看返回顺序和原文依据。","scan"));return;
    }
    args.top_k=Number($("#limit select").value);
    if(!state.session.local){args.semantic=$("#semantic").checked;args.rerank=$("#rerank").checked}
  }
  if(more)args.cursor=state.cursor;
  if(page==="capture")return capturePage(args,id);
  if(page==="operations")return maintenance(args,id,more);
  const loading=el("div","empty","正在读取…");list.append(loading);
  try{
    const data=await api(page==="graph"?"memories":page,args);
    if(id!==state.request)return;
    loading.remove();
    if(!state.count)list.replaceChildren();
    if(data.status==="unavailable"||data.restart_required)throw Error(data.restart_required?"目录已变化，请重新扫描":"数据源暂不可用，请检查连接");
    state.cursor=data.next_cursor;
    if(page==="review")review(data);
    if(page==="brief"){
      diagnostics(data);
      const sections={overview:"项目概览",decisions:"架构决策",continuation_sources:"后续事项",playbooks:"操作流程"};
      for(const [key,records] of Object.entries(data.sections))for(const record of records)appendEntry({record,section:sections[key]});
    }
    if(page==="search")diagnostics(data);
    if(page==="timeline")data.results=timelineEvents(data);
    if(page==="history"){
      state.messages.push(...data.results);
      if(data.last_import)importReceipt(data.last_import);
      notice("历史库独立检索 · 长消息按片段展示 · 不进入活跃记忆");
    }
    if(["memories","graph","history"].includes(page)){
      state.partial ||= data.partial;
      if(state.partial)notice("部分记录缺少可核验的原文或范围，已跳过。",true);
    }
    for(const [i,record] of (data.results||[]).entries())appendEntry({record,rank:page==="search"?i+1:null});
    if(!state.count){
      const message=data.issue?"读取未完成":state.cursor||state.partial||data.status==="partial"?"已读部分暂无匹配":page==="review"?"暂无整理建议":page==="history"?"没有匹配的历史对话":page==="timeline"?"暂无决策记录":"没有匹配的记忆";
      let hint=state.cursor?"可以继续加载后续记录。":"请检查项目范围和筛选条件。";
      if(page==="memories"&&!state.cursor&&!state.partial&&!data.issue&&data.status!=="partial"){
        if(args.query||args.type)hint="请清空搜索词并选择「全部类型」。";
        else hint=(state.session.readonly?"":"点右上角「新建记忆」，或")+"让连接到同一存储的 AI 客户端保存记忆，再刷新页面。历史对话需单独导入。";
      }
      if(page==="memories"&&state.scope&&!args.query&&!args.type&&!state.cursor&&!state.partial&&!data.issue&&data.status!=="partial"){
        panes.classList.add("blank");
        const first=empty("「"+projectName(state.scope)+"」还没有记忆",state.session.readonly?"可以切换项目或等待客户端写入。":"从第一条记忆开始，或从对话中提取。","folder");
        if(!state.session.readonly)first.append(button("新建记忆","primary",()=>editMemory([])),button("接入与采集","outline",()=>navigate("capture")));
        detail.replaceChildren(first);return;
      }
      const blank=empty(message,hint);
      if(page==="memories"&&!args.query&&!args.type&&!state.cursor&&!state.partial&&!data.issue)
        blank.append(button("接入与采集","outline",()=>navigate("capture")));
      list.append(blank);
      detail.replaceChildren(empty(page==="review"?"整理预览":"暂无可展示的原文",page==="review"?"整理建议不会自动修改记忆。":""));
    }
    summary();$("#more").hidden=!state.cursor;
  }catch(error){
    if(id!==state.request)return;
    loading.remove();notice(error.message,true);
    if(!state.count)detail.replaceChildren(empty("读取未完成","使用顶部刷新按钮重试。","refresh"));
    $("#more").hidden=!more;
  }
}
$("#more").onclick=()=>run(true);
async function start(){
  if(typeof initProjects!=="function"||typeof clearSelection!=="function"||
      typeof stopCapture!=="function"||typeof importDialog!=="function"){
    $("#gate").replaceChildren(empty("管理页组件未加载完整","请完全退出 OneMem 应用后重新打开，使用新打开的页面。命令行用户请重启管理服务。","refresh"));
    return;
  }
  if(!token&&!launcher)return logout();
  try{
    if(launcher&&!launchCsrf){
      const launch=await api("launcher",{},true);
      hasLab=launch.lab===true;
      launchCsrf=launch.csrf;
      theme(launch);
      if(!token){
        expiry=setTimeout(logout,launch.remaining*1000);
        $("#gate").hidden=true;
        showModes(launch);
        return;
      }
    }
    const info=await api("session");
    theme(info);
    clearTimeout(expiry);expiry=setTimeout(logout,info.remaining*1000);
    const last=JSON.parse(sessionStorage.getItem("one-return")||"null");
    sessionStorage.removeItem("one-return");
    if(launcher&&last&&!info.locked)info.scope=last.scope;
    state.session=info;state.scope=info.scope;
    $('[data-page="archives"]').hidden=!info.archive;
    if(!info.readonly){
      $(".readonly").replaceChildren(icon("check",15),"可写模式");
      $("#create").onclick=()=>state.scope?editMemory([]):chooser("create");
    }
    $(".readonly").append(icon("down",14));
    $("#modeHint").hidden=info.locked||!info.readonly;
    sessionStorage.setItem(sessionKey,token);
    initProjects(info);
    if(info.console_url){$("#external").hidden=false;$("#external").href=info.console_url}
    $("#gate").hidden=true;$("#app").hidden=false;
    navigate(launcher&&last&&Object.hasOwn(labels,last.page)?last.page:!info.local&&info.scope!=="global"?"brief":"memories");
    if(info.project_warning)toast(info.project_warning);
  }catch{
    if(!token&&!launcher)return;
    $("#app").hidden=true;$("#gate").hidden=false;
    $("#gate").replaceChildren(empty(state.session?"管理页初始化失败":"无法连接本机服务",
      "请退出并重新打开 OneMem，使用新打开的页面。命令行用户请重启管理服务并打开完整链接。","refresh"));
  }
}
start();
