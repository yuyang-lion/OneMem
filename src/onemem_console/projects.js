"use strict";

const projectNames=new Map();
let projectPicker=null;
function projectHeader(){
  const name=projectName(state.scope);
  $("#pick span").textContent=$("#crumb").textContent=name;
  $("#pick").title=state.session.locked?"已锁定 · "+name:"选择项目 · "+name;
  $("#crumb").title=state.scope||name;
  $("#pageLabel").textContent=state.page==="memories"?"记忆":labels[state.page];
}
function resetProjects(){
  projectPicker?.close(false);projectNames.clear();
  $("#buckets").replaceChildren();$("#find").value=$("#name").value="";
  sessionStorage.removeItem("project-view");
}
function chooser(destination=null){
  projectPicker?.open(destination);
}
function initProjects(info){
  const pop=$("#popover"),pick=$("#pick"),add=$("#add"),maker=$("#maker"),field=$("#name");
  const find=$("#find"),box=$("#buckets"),submit=$("#enter"),note=$("#note"),status=$("#projectStatus");
  for(const [scope,name] of Object.entries(info.project_names||{}))projectNames.set(scope,name);
  pick.prepend(icon("folder",18));pick.append(icon(info.locked?"lock":"down",16));
  add.hidden=$("#projectFoot").hidden=info.locked||info.readonly;
  if(info.locked){pick.disabled=true;return}
  // Read-only sessions remember navigation in this tab only.
  let recent=[];
  if(info.readonly){
    try{
      const previous=JSON.parse(sessionStorage.getItem("project-view"));
      if(previous?.session===token&&previous.items.length){
        recent=previous.items;state.scope=info.scope=recent[0];
      }
    }catch{}
  }
  let rows=[],pending=false,serial=0,destination=null,editing=null,viaMenu=false,removed=false;
  const fold=s=>s.normalize("NFKC").trim().toLowerCase();
  function place(){
    if(pop.hidden)return;
    const rect=$("#switch").getBoundingClientRect();
    pop.style.top=rect.bottom+7+"px";pop.style.left=rect.left+"px";
    pop.style.maxHeight=Math.max(90,innerHeight-rect.bottom-18)+"px";
    pop.style.width=Math.min(innerWidth-rect.left-14,innerWidth<=780?rect.width:290)+"px";
  }
  function close(focus=true){
    const target=add.getAttribute("aria-expanded")==="true"?add:pick;
    serial++;pop.hidden=true;
    pick.setAttribute("aria-expanded","false");add.setAttribute("aria-expanded","false");
    if(focus)target.focus({preventScroll:true});
  }
  function showForm(row=null,via=false){
    if(pending)return;
    viaMenu=via;editing=row;
    $("#picker").hidden=true;maker.hidden=false;pop.hidden=false;pop.scrollTop=0;
    pick.setAttribute("aria-expanded","false");add.setAttribute("aria-expanded","true");
    $("#formTitle").textContent=row?"重命名项目":"新建项目";
    pop.setAttribute("aria-label",$("#formTitle").textContent);
    submit.textContent=row?"保存名称":"创建并进入";
    field.value=row?row.name:via?find.value.trim():"";
    validate();place();field.focus({preventScroll:true});field.select();
  }
  function validate(){
    const key=fold(field.value);
    const match=rows.find(r=>r.scope!==editing?.scope&&[fold(r.name),fold(r.scope)].includes(key));
    const error=match?(match.removed?"项目已移除，可从列表恢复。":"项目名称已存在，请直接选择。"):
      ["global","全局记忆","全部范围"].includes(key)||key.includes("|")?"请避开保留名称和分隔符 |。":"";
    note.textContent=error||(editing?"仅修改显示名。客户端仍使用项目标识「"+editing.scope+"」。":"创建后将自动切换到新项目。");
    note.classList.toggle("bad",!!error);
    submit.disabled=!!error||!key||pending||editing?.name===field.value.trim();
  }
  function enter(scope,created=false){
    const next=destination||state.page;
    close();state.scope=scope;
    if(next==="create"){navigate("memories");editMemory([]);return}
    const unavailable=(!scope&&next!=="capture")||(scope==="global"&&["brief","history"].includes(next));
    navigate(created||unavailable?"memories":next);
    if(created)toast("已创建并进入「"+projectName(scope)+"」");
  }
  async function change(params,done){
    if(pending)return;
    pending=true;const id=serial;
    pop.setAttribute("aria-busy","true");
    for(const control of pop.querySelectorAll("input,button"))control.disabled=true;
    const target=maker.hidden?status:note;
    target.textContent="正在保存…";
    submit.disabled=true;
    try{
      const result=await api("project_change",params);
      if(id===serial&&state.session)done(result);
    }catch(error){
      if(id===serial){target.textContent=error.message;target.classList.add("bad")}
    }finally{
      pending=false;
      pop.removeAttribute("aria-busy");
      for(const control of pop.querySelectorAll("input,button"))control.disabled=false;
    }
  }
  function choose(scope){
    if(pending)return;
    if(info.readonly){
      recent=[scope,...recent.filter(s=>s!==scope)].slice(0,100);
      sessionStorage.setItem("project-view",JSON.stringify({session:token,items:recent}));
      enter(scope);return;
    }
    change({scope,operation:"select"},()=>enter(scope));
  }
  function removal(row){
    close();
    const {scope,version,active,archive,history}=row;
    const hasData=active+archive+history>0;
    const {body,foot,err,busy}=modal(hasData?"从列表移除项目":"删除空项目",scope);
    body.append(el("p","","活跃记忆 "+active+" 条 · 归档 "+archive+" 条 · 历史片段 "+history+" 个"),
      el("p","note",hasData?"仅从本机项目列表移除。记忆和历史仍保留，可在「已移除项目」中恢复。":"将删除这个空项目。已有备份和任务不受影响。"));
    foot.append(button("取消","outline",()=>$("#manage").close()),
      button(hasData?"确认移除":"确认删除","primary danger",async()=>{
        busy(true);
        try{
          await api("project_change",{scope,operation:"remove",version,confirm:true});
          if(!body.isConnected)return;
          $("#manage").close();
          if(!hasData)projectNames.delete(scope);
          if(state.scope===scope){state.scope=info.local?"":"global";navigate("memories")}
          toast(hasData?"项目已移除，记录已保留":"已删除空项目");
        }catch(error){err.textContent=error.message}
        finally{busy(false)}
      }));
  }
  function option(scope,symbol,row=null){
    const line=el("div","project-line"),active=scope===state.scope;
    const b=button("","option",()=>choose(scope));
    b.title=projectName(scope);
    b.append(icon(symbol,17),el("span","",b.title));
    if(active){b.append(icon("check",17));b.setAttribute("aria-current","true");line.classList.add("active");b.classList.add("active")}
    line.append(b);box.append(line);
    if(!row||info.readonly)return;
    const menu=el("div","project-actions");menu.hidden=true;
    const more=button("","project-more",()=>{
      const open=menu.hidden;
      box.querySelectorAll(".project-actions").forEach(m=>m.hidden=true);
      box.querySelectorAll(".project-more").forEach(m=>m.setAttribute("aria-expanded","false"));
      menu.hidden=!open;more.setAttribute("aria-expanded",String(open));
      if(open)menu.scrollIntoView({block:"nearest"});
    });
    more.append(icon("more",18));more.title="管理项目";more.ariaLabel="管理项目 "+row.name;
    more.setAttribute("aria-expanded","false");
    line.append(more);
    if(row.name!==scope)menu.append(el("p","note","项目标识 · "+scope));
    menu.append(button("重命名","",()=>showForm(row,true)),
      button(row.active+row.archive+row.history?"从列表移除":"删除空项目","danger",()=>removal(row)));
    box.append(menu);
  }
  function options(){
    const q=fold(find.value);
    box.replaceChildren();box.scrollTop=0;
    const matches=rows.filter(r=>r.removed===removed&&(!q||fold(r.name).includes(q)||fold(r.scope).includes(q)));
    box.append(el("h4","",removed?"已移除项目":"选择项目"));
    for(const row of matches){
      if(!removed)option(row.scope,"folder",row);
      else{
        const restore=button("","option",()=>change({scope:row.scope,operation:"restore",version:row.version},()=>enter(row.scope)));
        restore.append(icon("folder",17),el("span","",row.name),"恢复");box.append(restore);
      }
    }
    if(!matches.length)box.append(el("div","empty",q?"没有匹配的项目":"暂无项目"));
    if(!removed&&!q){
      if(!destination||destination==="create")box.append(el("div","sep"));
      if(info.local&&!destination)option("","grid");
      if(destination!=="history"&&destination!=="capture")option("global","stack");
    }
    if(!info.readonly&&(removed||rows.some(r=>r.removed))){
      box.append(button(removed?"返回项目列表":"已移除项目","note",()=>{removed=!removed;find.value="";options()}));
    }
    $("#new").replaceChildren(icon("plus",17),q&&!matches.length?"用此名称新建项目":"新建项目");
  }
  function showList(){
    maker.hidden=true;$("#picker").hidden=false;pop.hidden=false;pop.scrollTop=0;
    pop.setAttribute("aria-label","选择项目");
    add.setAttribute("aria-expanded","false");pick.setAttribute("aria-expanded","true");
    options();place();find.focus({preventScroll:true});
  }
  async function open(next=null,create=false){
    if(pending)return;
    if(!$("#switch").getClientRects().length)return;
    $("aside").scrollTop=0;
    destination=next;removed=false;find.value="";rows=[];
    const id=++serial;
    $("#toast").hidden=true;
    status.classList.remove("bad");status.textContent="正在读取项目…";
    if(create)showForm();else showList();
    if(create&&!info.local)return;
    try{
      const result=await api("projects",{scope:state.scope});
      if(id!==serial)return;
      rows=result.results;
      if(recent.length)rows.sort((a,b)=>(recent.indexOf(a.scope)+1||101)-(recent.indexOf(b.scope)+1||101));
      projectNames.clear();
      for(const r of rows)projectNames.set(r.scope,r.name);
      projectHeader();
      status.textContent=result.partial?"部分项目未加载，请稍后重试。":"";
      if(maker.hidden)options();else if(!pending)validate();
    }catch(error){if(id===serial)status.textContent=error.message}
  }
  projectPicker={open,close};
  pick.onclick=()=>{if(!pending){if(!pop.hidden&&maker.hidden)close();else open()}};
  add.onclick=()=>{if(!pending){if(!pop.hidden&&!maker.hidden)close();else open(null,true)}};
  $("#new").onclick=()=>showForm(null,true);
  $("#close").onclick=()=>close();
  $("#cancel").onclick=()=>viaMenu?showList():close();
  field.oninput=validate;find.oninput=options;
  maker.onsubmit=e=>{
    e.preventDefault();validate();if(submit.disabled)return;
    const args=editing?{operation:"rename",scope:editing.scope,version:editing.version}:{operation:"create",scope:state.scope};
    change({...args,name:field.value.trim()},result=>{
      projectNames.set(result.scope,result.name);
      if(!editing)enter(result.scope,true);
      else{close();projectHeader();run();toast("项目已重命名")}
    });
  };
  document.addEventListener("pointerdown",e=>{
    if(!pop.hidden&&!pop.contains(e.target)&&!$("#switch").contains(e.target)&&!pending)close(false);
  });
  document.addEventListener("keydown",e=>{
    if(pop.hidden||e.isComposing)return;
    if(e.key==="Escape"){e.preventDefault();if(!pending)close();return}
    if(e.key==="Tab"){
      const focusable=Array.from(pop.querySelectorAll("button,input")).filter(n=>n.getClientRects().length&&!n.disabled);
      if(e.shiftKey&&document.activeElement===focusable[0]){e.preventDefault();focusable.at(-1)?.focus()}
      else if(!e.shiftKey&&document.activeElement===focusable.at(-1)){e.preventDefault();focusable[0]?.focus()}
      return;
    }
    if(!maker.hidden)return;
    const nodes=[find,...box.querySelectorAll(".option")];if(!info.readonly)nodes.push($("#new"));
    const i=nodes.indexOf(document.activeElement);
    if(["ArrowDown","ArrowUp"].includes(e.key)){e.preventDefault();nodes[(i+(e.key==="ArrowDown"?1:-1)+nodes.length)%nodes.length].focus()}
    if(e.key==="Enter"&&i===0&&nodes[1]&&!removed){e.preventDefault();nodes[1].click()}
  });
  addEventListener("resize",place);
  $("aside").onscroll=()=>{if(!pop.hidden&&$("aside").scrollTop>0&&!pending)close(false)};
}
