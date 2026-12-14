"use strict";

const verbs={resume:"核对并继续",create:"新建记忆",edit:"编辑记忆",merge:"合并记忆",archive:"归档记忆",delete:"删除记忆",restore:"恢复记忆",
  queue:"生成项目简报",report:"更新整理报告",backup:"创建备份"};
const selected=new Map();
function clearSelection(){
  selected.clear();
  $("#selection").replaceChildren();$("#selection").hidden=true;
  const button=$("#mergeChoice");if(button)button.textContent="加入合并";
}
function mergeChoice(record){
  const key=record.doc_id;
  const choice=button(selected.has(key)?"取消选择":"加入合并","outline",()=>{
    const bar=$("#selection"),first=selected.values().next().value;
    if(selected.has(key))selected.delete(key);
    else{
      if(first&&(record.type!==first.type||record.scope!==first.scope))return toast("请选择同一范围、同一类型的记忆");
      if(selected.size>=10)return toast("单次最多合并 10 条记忆");
      selected.set(key,record);
    }
    if(!selected.size)return clearSelection();
    choice.textContent=selected.has(key)?"取消选择":"加入合并";
    const merge=button("合并所选","primary",()=>editMemory([...selected.values()]));
    merge.disabled=selected.size<2;
    bar.replaceChildren(el("span","grow","已选 "+selected.size+" 条 · "+projectName(record.scope)+" · "+types[record.type]),
      button("清空选择","",clearSelection),merge);bar.hidden=false;
  });
  choice.id="mergeChoice";
  return choice;
}
let toastTimer;
function toast(message){
  const box=$("#toast");box.textContent=message;box.hidden=false;
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.hidden=true,3800);
}
function modal(label,scope){
  $("#toast").hidden=true;
  const dialog=$("#manage"),head=el("div","hero"),body=el("div","formbody"),foot=el("div","row actions");
  const title=el("h2","",label),err=el("p","warn"),close=button("","",()=>dialog.close());
  title.id="dialogTitle";err.role="alert";close.ariaLabel="关闭";close.append(icon("close"));
  head.append(title,close);
  dialog.replaceChildren(head,el("p","note","项目范围 · "+projectName(scope)),body,err,foot);
  dialog.oncancel=e=>{if(close.disabled)e.preventDefault()};
  dialog.onclose=()=>dialog.replaceChildren();
  if(!dialog.open)dialog.showModal();
  dialog.scrollTop=0;
  return {body,foot,err,busy(active){
    for(const node of dialog.querySelectorAll("button,input,textarea,select"))node.disabled=active;
  }};
}
function field(box,label,input){
  const wrap=el("label","input-label",label);
  wrap.append(input);box.append(wrap);return input;
}
async function editMemory(records,saved){
  const scope=records[0]?.scope||state.scope;
  const operation=records.length>1?"merge":records.length?"edit":"create";
  const {body,foot,err}=modal(verbs[operation],scope);
  const sources=Object.fromEntries(records.map(r=>[r.doc_id,r.revision]));
  if(records.some(r=>r.type!==records[0].type||r.scope!==scope)){
    err.textContent="只能合并同一范围和类型的记忆。";return;
  }
  let draft=saved;
  if(!draft){
    body.textContent="正在读取完整内容…";
    try{
      const docs=await Promise.all(records.map(r=>api("editor",{scope,doc_id:r.doc_id,revision:r.revision})));
      if(!body.isConnected)return;
      draft={type:records[0]?.type||"project",title:(docs[0]?.title||"").replace(/^\[L[0-4]-\w+\]\s+/,""),
        tags:[...new Set(docs.flatMap(d=>d.tags))],content:[...new Set(docs.map(d=>d.content))].join("\n\n")};
    }catch(error){body.replaceChildren();err.textContent=error.message;return}
  }
  body.replaceChildren();
  if(records.length>1)body.append(el("p","note","请整理以下 "+records.length+" 条原文。确认后将归档原记录，并保留一条合并结果。"));
  const kind=field(body,"类型",el("select"));
  for(const [key,value] of Object.entries(types))kind.add(new Option(value,key));
  kind.value=draft.type;kind.disabled=!!records.length;
  const name=field(body,"标题",el("input"));name.value=draft.title;name.maxLength=512;
  const tags=field(body,"标签（用逗号分隔）",el("input"));tags.value=draft.tags.join(", ");
  const initial=tags.value;
  const content=field(body,"正文 · Markdown",el("textarea"));content.value=draft.content;
  if(draft.extracted_from&&!state.session.local)
    body.append(el("p","note","预览时会使用当前知识库查重，确认后才保存记忆。"));
  const next=button("预览变更","primary",()=>{
    if(!name.value.trim()||!content.value.trim()){err.textContent="请填写标题和正文。";return}
    const updated={type:kind.value,title:name.value.trim(),content:content.value.trim(),
      tags:tags.value===initial?draft.tags:tags.value.split(/[,，]/).map(v=>v.trim()).filter(Boolean)};
    if(draft.extracted_from)updated.extracted_from=draft.extracted_from;
    const params={scope,operation,draft:updated};
    if(records.length)params.sources=sources;
    preview(params,()=>editMemory(records,updated));
  });
  foot.append(next);name.focus();
}

async function preview(params,back){
  const {operation,scope}=params;
  const deleting=operation==="delete";
  const {body,foot,err,busy}=modal("确认"+verbs[operation],scope);
  if(deleting)foot.append(button("取消","outline",()=>$("#manage").close()));
  if(back)foot.append(button("返回修改","outline",back));
  body.textContent="正在核对…";
  let plan;
  try{plan=await api("prepare",params)}
  catch(error){body.replaceChildren();err.textContent=error.message;return}
  if(!body.isConnected)return;
  body.replaceChildren();
  const note={resume:"继续上次已确认的操作。若写入尚未完成，将按原计划继续处理。",create:"确认后将保存为一条新记忆。",edit:"当前版本将移入归档。",merge:"以下原记录将全部归档，合并结果成为新的活跃记忆。",
    archive:"归档后不再参与活跃检索，之后可在归档页恢复。",restore:plan.replacement?"将先归档下方同名的当前版本，再恢复所选版本。":"恢复后将重新参与检索。",
    delete:"此操作将永久删除这条活跃记忆，不会创建归档，无法撤销。已有归档和备份不受影响。"+(state.session.archive?"如需保留，请取消并选择「归档」。":""),
    queue:"任务会进入本机队列，由独立运行的 worker 处理。",report:"重新扫描本范围并替换最近的报告，不发送外部提醒。",
    backup:state.session.local?"导出本范围的活跃记忆与归档，生成独立的 SQLite 文件。":"导出本范围的活跃记忆原文与清单，生成 ZIP 文件。归档库不包含在内。"};
  body.append(el("p",deleting?"danger":"note",note[operation]));
  if(deleting)body.append(el("h4","",types[plan.type]));
  for(const item of plan.originals||[])body.append(el("div","source-name",item));
  if(plan.draft){
    body.append(el("h3","",plan.draft.title),el("p","note",types[plan.draft.type]+" · "+(plan.draft.tags.join("、")||"无标签")),
      el("pre","",plan.draft.content));
  }
  for(const [label,text] of [["当前同名版本",plan.replacement],["待恢复原文",plan.archived],["任务描述",plan.task]])
    if(text)body.append(el("h4","",label),el("pre","",text));
  const similar=!!plan.similar?.length;
  if(similar)body.append(el("h3","warn","发现相似记忆，请核对是否重复"));
  for(const d of plan.diffs||plan.similar||[]){
    body.append(el("h4","","对比 · "+d.title),el("div","note","原标签 · "+(d.current_tags?.join("、")||"无")),
      el("pre","diff",d.diff||"正文相同"));
    if(d.diff_truncated)body.append(el("p","warn","差异过长，仅显示前一部分，请核对完整原文。"));
  }
  const check=el("input");check.type="checkbox";
  if(similar){const choice=el("label","row");choice.append(check,"已核对相似记录，仍需单独保存");body.append(choice)}
  const commit=button(deleting?"永久删除":"确认"+verbs[operation],deleting?"primary danger":"primary",async()=>{
    if(similar&&!check.checked){err.textContent="请先确认是否需要单独保存。";return}
    busy(true);err.textContent="正在提交，请稍候…";
    try{
      const result=await api("commit",{scope,ticket:plan.ticket,confirm:true,keep_separate:check.checked});
      if(!body.isConnected)return;
      if(result.action==="pending"){
        err.textContent="写入结果待核实。请稍后在这里重试，或在「任务与备份」中继续。";
        commit.textContent="核对并重试";return;
      }
      $("#manage").close();clearSelection();
      toast(({created:"已新建记忆",updated:"已保存并归档旧版本",merged:"已合并并归档原记录",archived:"已移入归档",deleted:"已删除记忆",
        restored:"已恢复到活跃记忆",queued:"任务已入队",reported:"整理报告已更新",backed_up:"已创建备份"})[result.action]);
      if(operation==="create"&&state.page==="capture")candidateSaved(params.draft);
      else if(["create","merge","restore"].includes(operation))navigate("memories");
      else run();
    }catch(error){
      err.textContent=error.message;
      if(deleting)commit.replaceWith(button("刷新列表","outline",()=>{$("#manage").close();clearSelection();run()}));
      else commit.textContent="重试确认";
    }
    finally{busy(false)}
  });
  foot.append(commit);
}
async function showArchived(r,serial){
  detail.append(chip(r),el("h2","",title(r)),el("p","note",shortTime(r)+" 归档 · "+projectName(r.scope)));
  const args={scope:r.scope,archive_id:r.archive_id,revision:r.revision};
  try{
    const doc=await api("archived",args);
    if(serial!==state.read)return;
    if(!state.session.readonly)detail.append(button("恢复","outline",()=>preview({...args,operation:"restore"})));
    detail.append(el("div","raw",doc.content),proof({...r,doc_id:r.archive_id}));
  }catch(error){if(serial===state.read)detail.append(el("p","warn",error.message))}
}

function queueJob(task=""){
  const scope=state.scope,{body,foot,err}=modal(verbs.queue,scope);
  const input=field(body,"任务描述",el("textarea"));input.maxLength=512;input.value=task;
  input.placeholder="例如，梳理下次发布前需要核对的架构决策";
  foot.append(button("预览任务","primary",()=>{
    if(!input.value.trim()){err.textContent="请填写任务描述。";return}
    preview({operation:"queue",scope,task:input.value},()=>queueJob(input.value));
  }));
  input.focus();
}
async function showJob(job){
  const scope=state.scope,{body,err}=modal("简报结果",scope);
  body.append(el("h3","",job.task||"项目简报"));
  try{
    const result=await api("job",{scope,job_id:job.job_id});
    body.append(el("p","note",result.scan.complete?"扫描完整":"扫描不完整"));
    const names={overview:"项目概览",decisions:"架构决策",continuation_sources:"后续事项",playbooks:"操作流程"};
    for(const [key,records] of Object.entries(result.sections)){
      if(records.length)body.append(el("h4","",names[key]));
      for(const r of records)body.append(el("h3","",title(r)),el("pre","",r.excerpt),proof(r));
    }
    if(result.status==="empty")body.append(el("p","note","生成时没有可用的记忆。"));
  }catch(error){err.textContent=error.message}
}
async function downloadBackup(scope,filename){
  try{
    const data=await api("download",{scope,filename});
    const link=el("a");link.href=URL.createObjectURL(data);link.download=filename;link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),60000);
  }catch(error){notice(error.message,true)}
}
async function maintenance(args,id,more){
  const work=$("#maintenance"),scope=args.scope,write=!state.session.readonly;
  if(!more)work.replaceChildren();
  const load=el("div","note","正在读取…");work.append(load);
  const panel=(label,action,handler)=>{
    const box=el("section","panel"),head=el("div","hero");head.append(el("h3","",label));
    if(write&&action)head.append(button(action,"outline",handler));
    box.append(head);work.append(box);return box;
  };
  try{
    const data=await api("operations",args);
    if(id!==state.request)return;
    load.remove();
    if(!more){
      if(data.pending.length){
        const pending=panel("待核实的操作");
        for(const item of data.pending){
          const row=el("div","row line");
          row.append(el("div","grow",verbs[item.operation]+" · "+item.titles.join("、")),
            button("核对并继续","outline",()=>preview({operation:"resume",scope,resume_id:item.resume_id})));
          pending.append(row);
        }
      }
      const report=panel("整理报告","更新报告",()=>preview({operation:"report",scope})),r=data.report;
      if(r){
        report.append(el("p",r.complete?"note":"warn",r.as_of+" · 已检查 "+r.matching_scope+" 条 · "+(r.complete?"扫描完整":"仅部分结果 · "+r.issues.join("、"))));
        const stats=el("div","metrics");
        for(const [name,value] of [["合并组",r.merge_candidates],["归档候选",r.archive_candidates],["长期未更新",r.stale_for_review],["其他待核对",r.other_for_review]]){
          const box=el("div","note",name);box.prepend(el("strong","",String(value)));stats.append(box);
        }
        report.append(stats,button("查看当前整理建议 →","link",()=>navigate("review")));
      }else report.append(el("p","note","暂无整理报告。可手动更新，或通过定期整理命令生成。"));
      const jobs=panel("后台任务",scope==="global"?"":"新建任务",()=>queueJob());jobs.id="jobs";
      jobs.append(el("p","note",scope==="global"?"选择具体项目后可以生成简报。":"由独立的 worker 生成项目简报。点击顶部刷新按钮查看最新状态。"));
      if(!data.jobs.length)jobs.append(el("p","note","暂无任务"));
      const files=panel("项目备份","创建备份",()=>preview({operation:"backup",scope}));
      files.append(el("p","note",(state.session.local?"SQLite · 活跃记忆和归档":"ZIP · 活跃 Markdown 和清单")+" · 最近 20 份 · 请妥善保管下载的原文"));
      if(!data.backups.length)files.append(el("p","note","暂无备份"));
      for(const file of data.backups){
        const row=el("div","row line");
        row.append(el("code","grow",file.filename),el("span","note",Math.ceil(file.bytes/1024)+" KB"));
        if(write)row.append(button("下载","outline",()=>downloadBackup(scope,file.filename)));
        files.append(row);
      }
    }
    const status={failed:"失败",queued:"排队中",running:"生成中",complete:"已完成"};
    for(const job of data.jobs){
      const row=el("div","row line"),info=el("div","grow");
      info.append(el("strong","",job.task||"项目简报"),el("p","note",new Date(job.updated*1000).toLocaleString()+" · 已尝试 "+job.attempts+" 次"));
      if(job.error)info.append(el("p","warn",job.error));
      row.append(info,el("span",job.status==="failed"?"warn":"tag",status[job.status]));
      if(job.status==="complete")row.append(button("查看简报","outline",()=>showJob(job)));
      if(job.status==="failed"&&write)row.append(button("重新创建","outline",()=>queueJob(job.task)));
      $("#jobs").append(row);
    }
    state.cursor=data.next_cursor;
    if(state.cursor){
      const next=button("加载更多任务","link",()=>{next.remove();run(true)});$("#jobs").append(next);
    }
  }catch(error){if(id===state.request){load.remove();notice(error.message,true)}}
}
