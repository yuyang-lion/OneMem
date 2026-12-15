"use strict";
const clientNames={codex:"Codex",claude:"Claude Code",cursor:"Cursor",workbuddy:"WorkBuddy"};
let watcher, candidateSaved=()=>{};
function stopCapture(){
  clearInterval(watcher);watcher=null;candidateSaved=()=>{};
  if(typeof stopMemoryConnect==="function")stopMemoryConnect();
  if(state.page==="capture")$("#maintenance").replaceChildren();
}
function capturePanel(label,note){
  const panel=el("section","panel");
  panel.append(el("h3","",label),el("p","note",note));
  return panel;
}
async function connectClient(client){
  const scope=state.scope;
  const {body,foot,err,busy}=modal("接入 "+clientNames[client],scope);
  try{
    const data=await api("connect_preview",{scope,client});
    if(!body.isConnected)return;
    body.append(el("h3","",data.label+" · "+data.file),
      el("p","",data.state==="replace"?"将替换已有的 "+data.name+" 连接，原服务将停止在此客户端中使用。":"将新增 "+data.name+" 服务。"),
      el("p","note","此配置对该客户端的所有项目生效。使用当前安装的 "+(state.session.local?"SQLite 数据库。":"WeKnora 知识库。")+"不会迁移旧数据。"));
    if(data.backup)body.append(el("p","note","原配置将在同一目录备份，备份可能包含授权信息，请妥善保管。"));
    foot.append(button("取消","outline",()=>$("#manage").close()),button("确认接入","primary",async()=>{
      busy(true);
      try{
        const result=await api("connect_commit",{scope,ticket:data.ticket,confirm:true});
        if(!body.isConnected)return;
        body.replaceChildren(el("h3","","配置已保存"),el("p","","重启 "+data.label+"，发起一次 OneMem 调用，然后刷新此页查看通信时间。"));
        if(result.backup)body.append(el("p","note","原配置备份 · "+result.backup));
        foot.replaceChildren(button("完成","primary",()=>{$("#manage").close();run()}));
      }catch(error){err.textContent=error.message}
      finally{busy(false)}
    }));
  }catch(error){err.textContent=error.message}
}
async function clientPanel(box,scope){
  try{
    const data=await api("clients",{scope});
    if(!box.isConnected)return;
    for(const item of data.results){
      const line=el("div","row line"),info=el("div","grow");
      const ok=item.state==="configured",blocked=item.state==="blocked";
      info.append(el("strong","",item.label));
      if(item.seen)info.append(el("div","note","本库最近通信 · "+new Date(item.seen).toLocaleString("zh-CN")));
      else if(ok)info.append(el("div","note","尚未收到通信，请重启客户端后刷新"));
      if(blocked)info.append(el("div","note",item.reason));
      line.append(info,el("span",ok?"tag":"note",({configured:"已配置",replace:"已有其他配置",new:"未配置",blocked:"待核对"})[item.state]));
      if(!state.session.readonly&&!blocked&&!ok)
        line.append(button("接入","outline",()=>connectClient(item.client)));
      box.append(line);
    }
  }catch(error){box.append(el("p","warn",error.message))}
}
async function sourcePanel(box,scope,id){
  const totals=new Map(),rows=el("div"),summary=el("p","note","正在统计…");
  box.append(rows,summary);
  let cursor=null,partial=false;
  async function load(){
    try{
      let count=0;
      summary.textContent="正在统计…";
      do{
        const data=await api("sources",cursor?{scope,cursor}:{scope});
        if(id!==state.request||!box.isConnected)return;
        for(const r of data.results){
          const group=totals.get(r.agent)||{count:0,latest:""};
          group.count+=r.count;
          if(r.latest>group.latest)group.latest=r.latest;
          totals.set(r.agent,group);
        }
        partial ||= data.partial;
        cursor=data.next_cursor;
      }while(cursor&&++count<(state.session.local?40:3));
      rows.replaceChildren();
      let total=0;
      for(const [name,item] of [...totals].sort((a,b)=>b[1].count-a[1].count)){
        const line=el("div","row line");
        total+=item.count;
        line.append(el("strong","grow",name),el("span","note",item.latest?new Date(item.latest).toLocaleDateString("zh-CN"):"日期未知"),el("span","tag",item.count+" 条"));
        rows.append(line);
      }
      summary.textContent=(cursor||partial?"部分统计":"合计")+" · "+total+" 条活跃记忆"+(partial?" · 已跳过无法核对的记录":"");
      if(cursor)summary.append(button("继续统计","outline",load));
    }catch(error){summary.textContent=error.message}
  }
  await load();
}
function sessionPicker(scope,onSelect){
  const {body,foot,err}=modal("选择本机会话",scope);
  const client=field(body,"客户端",el("select"));
  for(const [key,label] of Object.entries(clientNames))client.add(new Option(label,key));
  const list=el("div","session-list"),note=el("p","note","只列出会话时间、大小与编号。请仅选择属于当前项目的对话。");
  let request=0;
  const find=button("列出会话","outline",async()=>{
    const n=++request;
    err.textContent="";list.replaceChildren();find.disabled=true;
    try{
      const data=await api("local_sessions",{scope,client:client.value});
      if(n!==request||!body.isConnected)return;
      if(!data.results.length)err.textContent="未找到可读取的会话，可改用导出文件。";
      if(data.limited)err.textContent="仅显示最近 200 个会话。";
      for(const item of data.results){
        const label=el("label","row"),check=el("input");check.type="checkbox";check.value=item.key;
        label.append(check,el("span","grow",new Date(item.updated*1000).toLocaleString("zh-CN")),
          el("span","note",Math.ceil(item.size/1024)+" KB"),el("code","",item.key.slice(0,7)));
        list.append(label);
      }
    }catch(error){err.textContent=error.message}
    finally{find.disabled=false}
  });
  client.onchange=()=>{request++;list.replaceChildren();err.textContent=""};
  body.append(note,find,list);
  foot.append(button("取消","outline",()=>$("#manage").close()),button("读取并提取","primary",()=>{
    const keys=Array.from(list.querySelectorAll(":checked"),c=>c.value);
    if(!keys.length||keys.length>20){err.textContent="请选择 1 至 20 个会话。";return}
    $("#manage").close();onSelect({sessions:{client:client.value,keys}});
  }));
}
function extractionPanel(box,scope,id,stats){
  if(!scope||scope==="global"){
    box.append(button("选择项目","outline",()=>chooser("capture")));return;
  }
  const controls=el("div","row"),out=el("div"),status=el("p","note"),actions=el("div","row");
  const file=el("input");file.type="file";file.accept=".json,.jsonl";file.hidden=true;
  const source=el("select");source.ariaLabel="JSONL 来源";
  for(const [key,label] of Object.entries(clientNames))source.add(new Option(label,key));
  let selected,serial=0,last=[],editing;
  const saved=new Set();
  function render(){
    out.replaceChildren();
    for(const item of last){
      if(saved.has(item.content))continue;
      const row=el("div","line"),head=el("div","row");
      head.append(el("span","tag",types[item.type]),el("span","grow note",item.extracted_from+(item.date==="1970-01-01"?"":" · "+item.date)),
        button("核对并保存","outline",()=>{editing=item;editMemory([],item)}));
      row.append(head,el("p","candidate",item.content));out.append(row);
    }
    if(!out.childElementCount)out.append(el("p","note","暂无新候选。可以直接导入历史对话，或在「记忆」中手动新建。"));
  }
  candidateSaved=()=>{
    if(editing)saved.add(editing.content);
    render();stats();
  };
  async function extract(payload,refresh=false){
    const n=++serial;
    if(!refresh){
      clearInterval(watcher);watcher=null;selected=payload;last=[];actions.replaceChildren();out.replaceChildren();
    }
    status.textContent="正在本机分析…";
    try{
      const data=await api("extract",{scope,...payload});
      if(n!==serial||state.request!==id||!box.isConnected)return;
      const label=payload.sessions?clientNames[payload.sessions.client]+" · "+payload.sessions.keys.length+" 个会话":"所选文件";
      status.textContent=label+" · "+data.messages+" 条消息 · "+data.candidates.length+" 条候选 · 跳过 "+data.blocked+" 条疑似敏感消息"+(data.limited?" · 仅列出末尾 60 条":"");
      last=data.candidates;render();
      if(refresh)return;
      if(state.session.history)actions.append(button("导入历史对话","outline",()=>importDialog(selected)));
      else actions.append(el("span","note","尚未配置独立历史库，可单独保存候选。"));
      if(payload.sessions){
        const watch=button("开启自动提取","outline",()=>{
          if(watcher){clearInterval(watcher);watcher=null;watch.textContent="开启自动提取";return}
          watcher=setInterval(()=>{if(!$("#manage").open)extract(selected,true)},30000);
          watch.textContent="停止自动提取";
        });
        actions.append(watch,el("p","note","开启后每 30 秒读取所选会话，离开本页即停止。"));
      }
    }catch(error){if(n===serial)status.textContent=error.message}
  }
  if(!state.session.locked)controls.append(button("选择本机会话","primary",()=>sessionPicker(scope,extract)));
  controls.append(button("选择对话文件","outline",()=>file.click()),file,el("span","note","JSONL 来源"),source);
  file.onchange=async()=>{
    const input=file.files[0];if(!input)return;
    file.value="";
    clearInterval(watcher);watcher=null;serial++;
    actions.replaceChildren();out.replaceChildren();
    if(input.size>16*1024*1024){status.textContent="文件超过 16 MiB，请先拆分。";return}
    try{
      const raw=await input.text();
      if(id!==state.request)return;
      extract({export:input.name.toLowerCase().endsWith(".jsonl")?{client:source.value,transcript:raw}:JSON.parse(raw)});
    }catch{status.textContent="无法读取文件，请选择 JSON 或 JSONL 文件。"}
  };
  box.append(controls,status,actions,out);
}
function capturePage({scope},id){
  stopCapture();
  const work=$("#maintenance"),grid=el("div","capture-grid");
  work.replaceChildren(grid);
  const left=el("div","capture-stack"),right=el("div","capture-stack");
  grid.append(left,right);
  if(!state.session.locked){
    const clients=capturePanel("客户端接入","配置对客户端的所有项目生效。最近通信仅记录通过此处接入的客户端调用。");
    left.append(clients);clientPanel(clients,scope);
  }
  const stats=()=>{
    const box=capturePanel("记忆来源","按当前范围的活跃记忆统计，日期为该来源最近一次更新。");
    right.replaceChildren(box);sourcePanel(box,scope,id);
  };
  stats();
  if(!state.session.readonly){
    const box=capturePanel("从对话提取记忆","在本机按规则识别用户明确表达的偏好、项目约定和决策。仅保存你确认的候选。历史对话可另行导入。");
    left.append(box);extractionPanel(box,scope,id,stats);
  }else left.append(capturePanel("当前为只读模式","请从可写管理页接入客户端、提取记忆或导入历史。"));
  if(typeof memoryConnectMount==="function")memoryConnectMount(work,id);
}
