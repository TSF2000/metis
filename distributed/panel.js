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
    button.disabled=complete;
    button.textContent=(isPaused?"恢复":"暂停")+(scope?"领取":"调度");
    button.onclick=()=>update({scope,paused:!isPaused});
  }
  control($("toggle"),"",paused);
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
  table("recent",s.recent.map(r=>[r.id,r.name,r.attempts,r.stamp?new Date(r.stamp*1000).toLocaleString():"未知"]),"暂无完成记录",4);
  text("sync","更新于 "+new Date().toLocaleTimeString());
}
let generation=0;
let timer;
async function update(change){
  clearTimeout(timer);
  const seq=++generation;
  try{
    if(change){
      document.querySelectorAll("button").forEach(b=>b.disabled=true);
      const res=await fetch("/pause",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(change)});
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
    document.querySelectorAll("button").forEach(b=>b.disabled=true);
  }finally{
    if(seq===generation) timer=setTimeout(()=>update(),3000);
  }
}
update();
