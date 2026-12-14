"use strict";

function svgNode(tag,attrs,text=""){
  const n=document.createElementNS("http://www.w3.org/2000/svg",tag);
  for(const [key,value] of Object.entries(attrs))n.setAttribute(key,String(value));
  n.textContent=text;return n;
}

// Place nodes by shortest verified distance from the selected root. Each edge
// also has a text equivalent so long labels and cycles remain inspectable.
function network(data,root,inspect){
  const distance=new Map([[root,0]]),positions=new Map();
  for(let i=0;i<3;i++)for(const e of data.edges){
    if(distance.get(e.source_id)===i&&!distance.has(e.target_id))distance.set(e.target_id,i+1);
  }
  const layers=[];
  for(const r of data.nodes)(layers[distance.get(r.doc_id)]??=[]).push(r);
  const height=Math.max(210,Math.max(...layers.map(layer=>layer.length))*88+48);
  const width=layers.length*222-34;
  const canvas=svgNode("svg",{width,height,role:"group","aria-label":"记忆之间的有向关系"});
  const defs=svgNode("defs",{}),arrow=svgNode("marker",{id:"arrow",viewBox:"0 0 10 10",refX:9,refY:5,
    markerWidth:6,markerHeight:6,orient:"auto-start-reverse"});
  arrow.append(svgNode("path",{d:"M0 0L10 5L0 10Z",fill:"var(--arrow)"}));defs.append(arrow);canvas.append(defs);
  layers.forEach((layer,i)=>layer.forEach((r,j)=>{
    positions.set(r.doc_id,{x:94+i*222,y:height/2+(j-(layer.length-1)/2)*88});
  }));
  for(const e of data.edges){
    const a=positions.get(e.source_id),b=positions.get(e.target_id);
    let d;
    if(a.x<b.x)d=`M${a.x+79} ${a.y} C${a.x+113} ${a.y} ${b.x-113} ${b.y} ${b.x-80} ${b.y}`;
    else if(a.x===b.x&&a.y===b.y)d=`M${a.x-24} ${a.y-30}c-8 -30 56 -30 48 0`;
    else if(a.x===b.x)d=`M${a.x+79} ${a.y}q19 ${(b.y-a.y)/2} 0 ${b.y-a.y}`;
    else d=`M${a.x} ${a.y-30}V13H${b.x}V${b.y-31}`;
    const line=svgNode("path",{d,fill:"none",stroke:"var(--edge)","stroke-width":1.6,"marker-end":"url(#arrow)"});
    line.append(svgNode("title",{},e.relation));canvas.append(line);
  }
  for(const r of data.nodes){
    const {x,y}=positions.get(r.doc_id);
    const g=svgNode("g",{transform:`translate(${x} ${y})`,tabindex:0,role:"button",
      "aria-label":"查看原文 "+title(r),class:r.doc_id===root?"root vertex":"vertex"});
    const chars=Array.from(title(r)),caption=chars.slice(0,9).join("")+(chars.length>9?"…":"");
    g.append(svgNode("title",{},title(r)),svgNode("rect",{x:-79,y:-30,width:158,height:60,rx:10}),
      svgNode("text",{x:-66,y:-7,"font-size":11},r.doc_id===root?"起点 · "+types[r.type]:types[r.type]),
      svgNode("text",{x:-66,y:15,"font-size":13,"font-weight":600},caption));
    g.onclick=()=>inspect(r);
    g.onkeydown=event=>{if(["Enter"," "].includes(event.key)){event.preventDefault();inspect(r)}};
    canvas.append(g);
  }
  const viewport=el("div","network");viewport.append(canvas);return viewport;
}
async function showGraph(r,serial,depth=state.depth||2){
  state.depth=depth;
  const head=el("div","row"),levels=el("select"),result=el("div");
  levels.ariaLabel="关系深度";
  for(let i=1;i<=3;i++)levels.add(new Option(i+" 层关系",String(i)));
  levels.value=String(depth);
  levels.onchange=()=>showGraph(r,++state.read,Number(levels.value));
  head.append(chip(r),el("span","grow note","关系起点"),levels);
  detail.replaceChildren(head,el("h2","",title(r)),result);
  result.append(el("p","note","正在核实关系两端的原文…"));
  const inspect=node=>{
    const {body}=modal(title(node),node.scope);
    source(node,body,serial);
  };
  try{
    const data=await api("graph",{scope:r.scope,root_ids:[r.doc_id],depth});
    if(serial!==state.read)return;
    const nodes=new Map(data.nodes.map(n=>[n.doc_id,n]));
    if(!nodes.has(r.doc_id)||nodes.get(r.doc_id).revision!==r.revision){
      result.replaceChildren(empty(data.status==="unavailable"?"关系暂不可用":"起点已变化或不再有效","请重新加载并核对来源。","refresh"));return;
    }
    result.replaceChildren(el("p",data.complete?"note":"warn",
      data.nodes.length+" 条记忆 · "+data.edges.length+" 条显式关系 · "+(data.complete?"点击节点查看原文":"仅展示已核实的部分结果")));
    result.append(network(data,r.doc_id,inspect));
    if(!data.edges.length){
      result.append(el("p","note","未找到可核实的关系。可在记忆正文单独一行写入 Related-Memory: depends_on 目标ID，保存后刷新。"));
    }else{
      result.append(el("h4","","关系明细"));
      for(const edge of data.edges){
        const a=nodes.get(edge.source_id),b=nodes.get(edge.target_id),line=el("div","edge row");
        line.append(button(title(a),"",()=>inspect(a)),el("code","",edge.relation+" →"),button(title(b),"",()=>inspect(b)));
        result.append(line);
      }
    }
    result.append(button("查看起点原文","outline",()=>inspect(r)));
  }catch(error){if(serial===state.read)result.replaceChildren(el("p","warn",error.message))}
}

function timelineEvents(data){
  const all=new Map([...state.events,...data.results].map(r=>[(r.archive_id?"archive:":"active:")+(r.archive_id||r.doc_id),r]));
  const events=[...all.values()],byKey=new Map();
  // A duplicated predecessor is ambiguous. Never infer versions by title.
  for(const r of events)byKey.set(r.event,byKey.has(r.event)?null:r);
  for(const r of events)r.parent=r.event!==r.previous?byKey.get(r.previous):null;
  events.sort((a,b)=>(Date.parse(b.updated_at)||0)-(Date.parse(a.updated_at)||0));
  state.events=events;state.count=0;state.read++;list.replaceChildren();detail.replaceChildren();
  state.partial ||= data.partial;
  const flags=["按已加载记录的更新或归档时间排序","仅连接有明确替代记录的决策"];
  if(!data.archive)flags.push("未配置独立归档库");
  if(data.next_cursor||state.partial)flags.push("当前仅展示部分记录");
  notice(flags.join(" · "),state.partial);
  return events;
}
function showDecision(r,serial){
  detail.append(el("span",r.archive_id?"note":"tag",shortTime(r)+(r.archive_id?" 归档":" 更新")));
  if(r.parent){
    const p=r.parent;
    const prior=el("div","prior-summary");
    prior.append(el("h4","","被替代版本 · "+shortTime(p)),el("p","",p.excerpt));
    detail.append(prior,button("查看被替代的决策 · "+title(p),"link prior",()=>{
      const i=state.events.indexOf(p),item=list.children[i];
      item.click();item.scrollIntoView({block:"nearest"});
    }));
  }
  if(r.archive_id){showArchived(r,serial);return}
  const box=el("div");
  detail.append(el("h2","",title(r)),box);source(r,box,serial);
}

function roleName(role){
  return new Map([["user","用户"],["assistant","助手"],["system","系统"],["tool","工具"]]).get(role);
}
function messageName(r){
  return title(r).replace(/ \[[a-f0-9]{12}:(\d+)\]$/,(_,n)=>r.node?"":" · 片段 "+n);
}
async function showMessage(r,serial){
  const box=el("div","note","正在读取历史原文…");
  detail.append(el("span","tag","历史库"),el("h2","",messageName(r)),box);
  try{
    let offset=0,raw="";
    do{
      const data=await api("history_source",{scope:r.scope,doc_id:r.doc_id,revision:r.revision,offset});
      if(serial!==state.read)return;
      if(data.status!=="ready")throw Error("历史原文已变化或暂不可读，请刷新后重试。");
      raw+=data.content;offset=data.next_offset;
    }while(offset!==null);
    const body=raw.split("\n\n").slice(2).join("\n\n").trim();
    let original;
    try{original=JSON.parse(body)}catch{/* A long message may span several independent chunks. */}
    const msg=original?.message,role=msg?.author?.role||msg?.role;
    const text=typeof msg?.content==="string"?msg.content:Array.isArray(msg?.content?.parts)?msg.content.parts.map(p=>typeof p==="string"?p:JSON.stringify(p)).join("\n"):"";
    box.replaceChildren();
    if(msg){
      const meta=el("div","row meta");
      meta.append(el("span","",roleName(role)||"消息"),
        el("span","","消息 ID · "+original.node_id));
      if(original.parent_id)meta.append(el("span","","上级消息 · "+original.parent_id));
      box.append(meta);
    }else box.append(el("p","note","这是长消息的独立片段。搜索标题中的会话名可查看其他片段。"));
    const tabs=el("div","tabs"),content=el("div");
    function render(full){
      content.className=full?"raw":"body";content.textContent=full?raw:text||body;
      tabs.replaceChildren(button("消息",full?"":"active",()=>render(false)),
        button("原始记录",full?"active":"",()=>render(true)),copyButton(content.textContent));
    }
    render(false);box.append(tabs,content);
    if(r.node){
      const links=el("div","message-links");
      for(const [index,other] of state.messages.entries()){
        if(other===r||r.conversation!==other.conversation)continue;
        const direction=r.parent===other.node?"上一条":other.parent===r.node?"后续回复":"";
        if(!direction)continue;
        const jump=button(direction+" · "+other.excerpt,"",()=>{
          const target=list.children[index];target.click();target.scrollIntoView({block:"nearest"});
        });
        links.append(jump);
      }
      if(links.childElementCount)box.append(links);
    }
    box.append(proof(r));
  }catch(error){if(serial===state.read)box.textContent=error.message}
}
function importStats(data){
  return `共 ${data.messages} 条消息 · 已保存 ${data.saved} 个片段 · 复用 ${data.reused} 个 · 拦截 ${data.blocked} 条消息 · 待核实 ${data.pending} 个 · 失败 ${data.failed} 个`;
}
function importReceipt(data){
  const bar=$("#lastImport");bar.hidden=false;
  bar.textContent="最近一次页面导入 · "+new Date(data.at).toLocaleString("zh-CN")+"　"+importStats(data);
  bar.classList.toggle("warn",!!(data.pending||data.failed||data.blocked));
}
function importDialog(provided){
  const selected=provided?.sessions||provided?.export?provided:null;
  const scope=state.scope,{body,foot,err,busy}=modal("导入历史对话",scope);
  const file=el("input");file.type="file";file.accept=".json,application/json";
  body.append(el("p","note","选择 ChatGPT conversations.json 或标准对话 JSON。请确认整个文件都属于此项目。仅写入独立历史库，疑似含凭据的消息将跳过。"));
  if(!selected)field(body,"对话文件",file);
  else body.replaceChildren();
  const next=button("预览导入","primary",async()=>{
    const input=file.files[0];
    if(!input&&!selected){err.textContent="请先选择 JSON 文件。";return}
    if(input?.size>16*1024*1024){err.textContent="文件超过 16 MiB，请使用命令行 --import-history 导入。";return}
    busy(true);err.textContent="正在检查文件…";
    let payload,plan;
    try{
      payload=selected||{export:JSON.parse(await input.text())};
      plan=await api("import_preview",{scope,...payload});
    }catch(error){
      err.textContent=error instanceof SyntaxError?"文件不是有效的 JSON。":error.message;busy(false);return;
    }
    if(!body.isConnected)return;
    busy(false);err.textContent="";
    body.replaceChildren(el("h3","",input?.name||"所选对话"),el("p","note","共 "+plan.messages+" 条消息 · 可处理 "+plan.chunks+" 个片段"),
      el("p",plan.blocked?"warn":"note","因疑似凭据将跳过 "+plan.blocked+" 条消息。已有片段将复用。"),
      el("p","note",state.session.local?"目标为本机独立历史数据库。":"确认后将把可导入的消息发送到已配置的 WeKnora 历史知识库。"));
    if(selected)body.append(el("p","warn","请确认所选对话均属于当前项目。将导入可处理的消息，包括助手回复。"));
    for(const text of plan.samples||[])body.append(el("div","source-name",text));
    const save=button("确认导入","primary",async()=>{
      busy(true);err.textContent="正在导入，请稍候…";
      try{
        const data=await api("import_commit",{scope,...payload,ticket:plan.ticket,confirm:true});
        if(!body.isConnected)return;
        payload=null;busy(false);err.textContent="";
        body.replaceChildren(el("h3","","导入结果"),el("p","",importStats(data)));
        if(data.pending||data.failed)body.append(el("p","warn","稍后重新导入相同文件以核对未完成项。已保存片段会复用。"));
        foot.replaceChildren(button("查看历史对话","primary",()=>{$("#manage").close();navigate("history")}));
        if(state.page==="history"){query.value="";run()}
      }catch(error){busy(false);err.textContent=error.message}
    });
    foot.replaceChildren(button(selected?"取消":"重新选择","outline",selected?()=>$("#manage").close():importDialog),save);
    save.disabled=!plan.chunks;
  });
  foot.append(next);
  if(selected)next.click();
}
