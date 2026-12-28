const $ = id => document.getElementById(id);
const text = (id,value) => { $(id).textContent = value; };
function element(tag, value, style="") {
  const e=document.createElement(tag);
  e.className=style;
  e.textContent=value;
  return e;
}
function table(id,rows,empty,n) {
  const body=$(id);
  body.replaceChildren();
  if(!rows.length){
    const c=body.insertRow().insertCell();
    c.colSpan=n; c.className="empty"; c.textContent=empty;
  }
  for(const values of rows){
    const tr=body.insertRow();
    for(const value of values){
      const td=tr.insertCell();
      td.append(value); td.title=td.textContent;
    }
  }
}
function render(s){
  const {total,done,running,paused}=s;
  const complete=done===total;
  text("state",complete?"已完成":paused?"调度已暂停":running?"执行中":"等待领取");
  $("state").className=paused?"tag warn":"tag";
  text("fraction",done+" / "+total+" 个任务");
  text("percent",(100*done/total).toFixed(1)+"%");
  for(const k of ["done","running","retries"]) text(k,s[k]);
  text("pending",total-done-running);
  $("doneBar").style.width=100*done/total+"%";
  $("activeBar").style.width=100*running/total+"%";
  text("speed",s.buckets.slice(-6).reduce((a,b)=>a+b,0));
  $("chart").replaceChildren(...s.buckets.map((v,i)=>{
    const bar=element("i","");
    bar.style.height=100*v/Math.max(1,...s.buckets)+"%";
    bar.title=(30-i)*10+" 至 "+(29-i)*10+" 秒前完成 "+v+" 个";
    return bar;
  }));
  function control(button,scope,isPaused){
    button.disabled=complete && !s.round;
    button.textContent=(isPaused?"恢复":"暂停")+(scope?"领取":"调度");
    button.onclick=()=>update({scope,paused:!isPaused,...(s.round?{round:s.round,op:"pause"}:{})});
  }
  control($("toggle"),"",paused);
  const legacy=!s.round && document.querySelector("nav span").textContent.startsWith("实战");
  const stop=$("stop"), exit=$("exit"), notice=$("notice");
  stop.hidden=!s.round || complete || s.stopped;
  exit.hidden=!s.round || complete;
  stop.disabled=exit.disabled=false;
  const warning=s.journal?"保留已提交着法和已完成的对局，当前未落子的搜索会重新计算。":"已完成的 "+done+" 对将保留。正在执行的 "+running+" 对会丢失本对进度，续跑时从头开始。";
  stop.onclick=()=>{
    if(confirm("停止本轮并保留连接？"+warning)) update({round:s.round,op:"stop"});
  };
  exit.textContent=s.stopped?"断开并退出":"停止并退出";
  exit.onclick=()=>{
    if(confirm("停止调度，断开所有节点并关闭主机？"+warning)) closePanel(null,s.round);
  };
  notice.hidden=true;
  if(s.stopped && !complete){
    text("state","已停止");
    text("toggle","继续本轮");
    notice.hidden=false;
    text("notice","已撤销未完成任务，在线节点将在下次心跳停止计算。继续后还需执行 "+(total-done)+" 对，单独暂停的节点仍保持暂停。");
  }else if(legacy && !complete){
    notice.hidden=false;
    const workers=s.nodes.filter(n=>n.active.length).map(n=>n.name+" ("+n.active.join(", ")+")");
    text("notice","旧版主机只能暂停派发。"+(workers.length?"运行中 "+workers.join("、")+"。":"")+
      "要立即停止，请先暂停调度，在两台副机的启动终端按 Ctrl+C，最后在主机终端按 Ctrl+C。已完成 "+done+" 对会保留，未完成的对需重跑。");
  }
  $("final").hidden=!s.close_id;
  if(s.close_id){
    const t=s.overall.native;
    text("score",s.overall.pairs+" 对换色 · "+t.wins+" 胜 "+t.draws+" 和 "+t.losses+" 负（含超时） · "+t.unfinished+" 局未完成");
    text("flags","原生方超时 "+t.native_timeouts+" 局 · 渐进方超时 "+t.progressive_timeouts+" 局");
    const button=$("toggle");
    button.disabled=false;
    button.textContent="关闭面板";
    button.onclick=()=>closePanel(s.close_id);
  }
  if(s.round) arena(s);
  else {
  const active=n=>n.age!==null && n.age<60;
  text("count",s.nodes.filter(active).length+" 近期活跃 / "+s.nodes.length+" 个节点");
  table("nodes",s.nodes.map(n=>{
    const btn=element("button","");
    control(btn,n.name,n.paused);
    const tasks=element("span",n.active.length?n.active.length+" · "+n.active.join(", "):"0");
    return [n.name,element("span",active(n)?"● 活跃":"未联系","tag"+(active(n)?"":" off")),
            n.age===null?"未知":n.age+" 秒前",tasks,n.done,btn];
  }),"等待节点首次领取任务",6);
  text("hint",paused?"全局暂停中。恢复全局调度后，单独暂停的节点仍会保持暂停。":"暂停后不再派发新任务，已领取的任务继续执行。");
  if(s.close_id) text("hint","副机调度已结束。关闭浏览器标签页后仍可重新访问，点击“关闭面板”停止本机服务。");
  }
  table("recent",s.recent.map(r=>[r.id,r.name,r.attempts,r.stamp?new Date(r.stamp*1000).toLocaleString():"未知"]),"暂无完成记录",4);
  text("sync","更新于 "+new Date().toLocaleTimeString());
}
async function closePanel(close_id,round){
  ++generation;
  clearTimeout(timer);
  document.querySelectorAll("button:not(dialog button)").forEach(b=>b.disabled=true);
  try{
    const response=await fetch("/close",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(round?{round,op:"stop"}:{close_id})});
    if(!response.ok) throw Error();
    text("sync","面板已关闭");
    text("hint",round?"已停止派发并保留已完成记录。主机约 7 秒后退出，失联副机请在其终端按 Ctrl+C。":"结果已保存在主机，可以关闭此标签页。");
    text("state",round?"已停止":"已完成");
    $("stop").hidden=$("exit").hidden=$("notice").hidden=true;
    if($("banner")) $("banner").hidden=true;
    if(round) document.querySelectorAll("article").forEach(a=>a.hidden=true);
    if(round){ $("notice").hidden=false; text("notice",$("hint").textContent); }
    document.querySelector(".title a").hidden=true;
    $("toggle").hidden=true;
    if($("rounds")) $("rounds").hidden=true;
    document.querySelector("footer").hidden=true;
    $("error").hidden=true;
  }catch(err){
    text("error","无法确认面板已关闭，请刷新页面或查看主机终端。");
    $("error").hidden=false;
  }
}
let generation=0;
let timer;
async function update(change){
  clearTimeout(timer);
  const seq=++generation;
  try{
    if(change){
      document.querySelectorAll("button:not(dialog button)").forEach(b=>b.disabled=true);
      const res=await fetch(change.round?"/arena":"/pause",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(change)});
      if(!res.ok) throw Error();
    }
    const res=await fetch("/state");
    if(!res.ok) throw Error();
    const state=await res.json();
    if(seq!==generation) return;
    render(state);
    $("error").hidden=true;
  }catch(err){
    if(seq!==generation) return;
    text("error",change?"无法确认操作结果，请核对刷新后的状态。":"无法刷新，当前数据可能过期。请检查面板服务和数据库。");
    $("error").hidden=false;
    document.querySelectorAll("button:not(dialog button)").forEach(b=>b.disabled=true);
  }finally{
    if(seq===generation) timer=setTimeout(()=>update(),3000);
  }
}
let selectedTask;
update();
function arena(s){
  const send=(op,scope,extra={})=>update({round:s.round,op,scope,...extra});
  function button(label,click){
    const b=element("button",label);
    b.onclick=click;
    return b;
  }
  const online=n=>n.connected && n.age!==null && n.age<12;
  if(s.journal) dashboard(s);
  document.querySelector("nav span").textContent=s.journal?"换色实战":s.total===2?"实战短测":"实战换色";
  document.querySelector("footer").textContent=s.folder+" · 每 3 秒刷新 · 断开后副机定期检查是否允许重连，彻底退出请关闭副机终端。";
  text("count",s.nodes.filter(online).length+" / 3 在线");
  text("hint",s.journal?"停止重派会暂停原节点领取，其他节点从最后存档续下。搜索缓存不迁移。暂停领取会跑完当前任务。":"暂停领取会跑完当前任务。停止重派会丢弃该对进度，暂停原节点领取，由其他可用节点从头接手。断开会收回该机全部未完成任务。");
  $("rounds").hidden=!s.close_id;
  if(s.close_id){
    $("toggle").textContent="关闭全部连接并退出";
    $("rounds").replaceChildren("节点待命", ...[false,true].map(full=>
      button(full?"新一轮正式测试":"新一轮短测",()=>send("next","",{full}))));
  }
  table("nodes",s.nodes.map(n=>{
    const role=n.name;
    const name=element("div",({desktop:"本机",laptop:"Windows 副机",mac:"Mac 副机"})[role]);
    if(n.hardware){
      if(s.guard && !n.hardware.guard)name.append(element("strong","旧版节点，需换包"));
      const [slots,threads,hash]=n.profile;
      name.append(element("small",n.hardware.cpu+" 逻辑核 · 配对时可用 "+(n.hardware.free?(n.hardware.free/1024).toFixed(1)+" GiB":"未知")),
                  element("small",slots+" 对并行 · "+threads+" 线程 · "+hash+" MiB / 引擎"));
    }
    if(s.journal && online(n)){
      const m=n.stats;
      const memory=m.total?((m.total-m.free)/1024).toFixed(1)+" / "+(m.total/1024).toFixed(1)+" GiB":"未知";
      name.append(element("small","CPU "+(m.load??"—")+"% · 内存 "+memory));
    }
    const tasks=element("div",n.active.length?"":"—");
    for(const id of n.active){
      const {attempt,seconds}=s.tasks[id];
      const row=element("div",id+" · "+Math.floor(seconds/60)+"分"+seconds%60+"秒 ");
      if(s.journal){
        const t=s.tasks[id];
        if(s.tasks[id].fen) row.append(button("看棋",()=>{
          selectedTask=id;
          viewTasks(s);
          $("viewer").scrollIntoView({behavior:"smooth",block:"center"});
        }));
        if(t.game) row.append(element("small","第 "+t.game+" 局 · "+t.ply+" 步 · "+speed(t.info)));
      }
      row.append(button("停止重派",()=>{
        if(confirm("停止 "+id+" 并暂停该节点领取？"+(s.journal?"其他节点将从最后存档续下。":"该对将从头重跑。"))) send("cancel",role,{id,attempt});
      }));
      tasks.append(row);
    }
    const controls=element("div","");
    const settings=button("资源",()=>{
      const dialog=$("limits");
      text("device",name.firstChild.textContent+" · 资源设置");
      const inputs=[$("slots"),$("threads"),$("memory")];
      const options=[[1,2,3,4],Array.from({length:13},(_,i)=>i),[0,64,128,256,512,1024]];
      inputs.forEach((input,i)=>{
        input.replaceChildren(...options[i].map(v=>new Option(v||"自动",v)));
        input.value=n.settings[i];
      });
      dialog.returnValue="";
      dialog.onclose=()=>{
        if(dialog.returnValue==="save") send("settings",role,{values:inputs.map(e=>Number(e.value))});
      };
      dialog.showModal();
    });
    settings.disabled=!!n.active.length;
    controls.append(settings,button(n.paused?"恢复领取":"暂停领取",()=>send("pause",role,{paused:!n.paused})),
      button(n.connected?"断开":"连接",()=>{
        if(!n.active.length || confirm("断开会停止该节点全部任务并重新排队，确定继续？"))
          send(n.connected?"disconnect":"connect",role);
      }));
    return [name,element("span",!n.connected?"已断开":!online(n)?"等待连接":n.paused?"暂停领取":n.active.length?"执行中":"待命",
      "tag"+(online(n)?"":" off")),n.age===null?"—":n.age+" 秒前",tasks,n.done,controls];
  }),"等待配对",6);
}
function speed(info){
  return info?.nps ? (info.nps/1e6).toFixed(2)+" MN/s · 深度 "+info.depth : "等候搜索数据";
}
function viewTasks(s){
  const ids=Object.keys(s.tasks).filter(i=>s.tasks[i].fen);
  const owner=id=>s.nodes.find(n=>n.active.includes(id))?.name;
  $("viewer").hidden=!ids.length;
  if(!ids.length)return;
  if(!ids.includes(selectedTask))selectedTask=ids.find(owner)||ids[0];
  $("taskTabs").replaceChildren(...ids.map(i=>{
    const b=element("button",i+" · "+(owner(i)||"待续"),i===selectedTask?"chosen":"");
    b.onclick=()=>{selectedTask=i;viewTasks(s);};
    return b;
  }));
  const t=s.tasks[selectedTask], [layout,side,,, ,number]=t.fen.split(" ");
  const symbols="kqrbnp", pieces="♚♛♜♝♞♟";
  const position=layout.replaceAll("/","").replace(/[1-8]/g,n=>" ".repeat(Number(n)));
  const last=t.moves.at(-1)||"";
  $("board").replaceChildren(...Array.from(position).slice(0,64).map((p,i)=>{
    const square="abcdefgh"[i%8]+(8-Math.floor(i/8));
    const classes=[(i%8+Math.floor(i/8))%2?"dark":"",p!==p.toLowerCase()?"lightpiece":"",
      last.includes(square)?"last":""];
    const tile=element("span",pieces[symbols.indexOf(p.toLowerCase())]||"",classes.join(" "));
    tile.title=square;
    return tile;
  }));
  text("gameTitle","第 "+t.game+" / 2 局 · 第 "+number+" 回合 · "+(side==="w"?"白":"黑")+"方走 · "+(t.white==="native"?"原生执白":"渐进执白"));
  const fmt=ms=>Math.floor(ms/60000)+":"+String(Math.floor(ms/1000)%60).padStart(2,"0");
  const clocks=t.clocks||[s.config[0]*1000,s.config[0]*1000];
  text("clocks","白 "+fmt(clocks[0])+"　黑 "+fmt(clocks[1]));
  text("search",owner(selectedTask)?speed(t.info)+" · 本步约 "+t.thinking+" 秒":"等待重新分配");
  text("saved","棋钟为落子后余时 · "+new Date(t.saved*1000).toLocaleTimeString()+" 已存档 · 开局后 "+t.ply+" 步 · 第 "+t.attempt+" 次领取");
  text("moves",t.moves.join(" "));
}
function setupRound(s){
  const form=$("setup");
  const keys=["pairs","base","inc","limit"];
  const preset=()=>{
    const values=[[3,12,1,2],[5,60,1,160],[5,300,2,400],[5,600,0,400]][$("preset").selectedIndex];
    $("guard").checked=$("preset").selectedIndex===3;
    keys.forEach((k,i)=>$(k).value=values[i]);
  };
  $("preset").onchange=preset;
  preset();
  $("choices").replaceChildren(...s.openings.map((moves,i)=>{
    const row=element("label","");
    const input=element("input","");
    input.type="checkbox";input.checked=true;input.value=i;
    row.append(input,moves.join(" "));
    return row;
  }));
  form.querySelector("form").onsubmit=e=>{
    if(e.submitter?.value!=="start")return;
    const openings=Array.from($("choices").querySelectorAll(":checked"),x=>Number(x.value));
    if(!openings.length){e.preventDefault();alert("请至少选择一个开局");return;}
    const full={openings,guard:$("guard").checked};
    if(full.guard && typeof s.guard!=="boolean"){
      e.preventDefault();
      alert("当前主机尚未加载余时保护，请重启新版主机并刷新页面。");
      return;
    }
    if(full.guard && $("preset").selectedIndex===3){
      const ready=s.nodes.filter(n=>n.connected && !n.paused && n.age!==null && n.age<12 && n.hardware?.guard);
      if(ready.length!==3){
        e.preventDefault();
        alert("600+0 三机对照需要三台新版节点在线并启用。请核对节点后重新打开配置。");
        return;
      }
    }
    for(const k of keys)full[k]=Number($(k).value);
    update({op:"next",round:s.round,full});
  };
  form.showModal();
}
function dashboard(s){
  $("banner").hidden=$("audit").hidden=false;
  text("config",s.folder+" · "+s.config[0]+"+"+s.config[1]+" · 最多 "+s.config[2]+" 半回合"+(s.guard?" · 余时保护 5%":" · 原渐进"));
  text("eta",s.done===s.total?"本轮完成":s.paused?"调度已暂停":s.eta===null?"预计剩余时间待估算":"预计剩余约 "+Math.ceil(s.eta/60)+" 分钟");
  $("custom").disabled=!(s.stopped||s.untouched||s.close_id);
  $("custom").title=$("custom").disabled?"先停止本轮或等待完成":"设置开局、棋钟和对数";
  $("custom").onclick=()=>setupRound(s);
  $("theme").disabled=false;
  const theme=dark=>{
    document.body.classList.toggle("night",dark);
    text("theme",dark?"浅色模式":"深色模式");
  };
  if(!$("theme").onclick){
    try{theme(localStorage.getItem("metis-dark")==="1");}catch{}
    $("theme").onclick=()=>{
      theme(!document.body.classList.contains("night"));
      try{localStorage.setItem("metis-dark",document.body.classList.contains("night")?"1":"0");}catch{}
    };
  }
  viewTasks(s);
  $("log").replaceChildren(...s.events.map(([stamp,event])=>element("div",new Date(stamp*1000).toLocaleTimeString()+"  "+event)));
  function percent(t,k="wins"){
    const n=t.wins+t.draws+t.losses;
    return n?(100*t[k]/n).toFixed(1)+"%":"—";
  }
  table("history",s.history.map(h=>{
    const t=h.overall.native;
    const nodes=element("div","");
    for(const [r,g] of Object.entries(h.workers))if(g.pairs)nodes.append(element("div",r+" · "+g.pairs+" / "+percent(g.native)));
    return [h.name+" · "+h.clock.join("+")+(h.guard?" · 保护 5%":" · 原渐进"),h.overall.pairs,[t.wins,t.draws,t.losses].join(" / "),percent(t),percent(t,"native_timeouts"),nodes];
  }),"同级目录暂无已完成实战",6);
}
