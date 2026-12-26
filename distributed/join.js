"use strict";
const $ = id => document.getElementById(id);
$("name").value = /Mac/i.test(navigator.platform) ? "mac" : "laptop";
const pin = (location.hash || location.pathname).slice(1);
if (/^[0-9]{6}$/.test(pin)) {
  $("code").value = pin;
  history.replaceState(null,"","/");
}
let session, ack, name, leaving, timer, busy;
function reset(message){
  session = ack = null;
  leaving = false;
  $("setup").hidden = false;
  $("live").hidden = true;
  $("start").disabled = false;
  $("leave").disabled = false;
  $("notice").textContent = message;
}
async function tick(){
  if(busy) return;
  busy = true;
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(),8000);
  try{
    const response = await fetch("/tick",{method:"POST",headers:{"Content-Type":"application/json"},
      signal:controller.signal,body:JSON.stringify({name,session,ack,leave:leaving,code:session?undefined:$("code").value})});
    if(response.status>=500) throw Error();
    const data = await response.json();
    if(!response.ok) return reset(data.error || "连接失败，请检查配对码");
    if(data.state==="left") return reset("已退出，可重新加入。");
    $("notice").textContent = "";
    $("setup").hidden = true;
    $("live").hidden = false;
    $("fraction").textContent = data.done+" / "+data.total;
    $("bar").max = data.total;
    $("bar").value = data.done;
    for(const node of ["desktop","laptop","mac"])
      $(node).textContent = (node===name?"本机 · ":"")+(data.workers[node]||0)+" 个";
    if(data.state==="done"){
      $("title").textContent = "任务已全部完成";
      $("msg").textContent = "可以关闭页面，联调结论请在主机查看。";
      $("leave").hidden = true;
      return;
    }
    session=data.session;
    ack=data.task;
    $("title").textContent = leaving?"正在退出":ack?"正在模拟测试":"已加入，等待分配";
    $("msg").textContent = ack?"当前任务 "+ack:"三台到齐后自动启动。若已暂停，请在主机恢复。";
    timer=setTimeout(tick,ack?1050:leaving?10:1700);
  }catch(e){
    if(!session || leaving) return reset("连接中断，请确认主机服务正常，等 15 秒后重新加入。");
    $("notice").textContent = "连接中断，正在重试。";
    timer=setTimeout(tick,2500);
  }finally{
    clearTimeout(timeout);
    busy=false;
  }
}
$("form").onsubmit=e=>{
  e.preventDefault();
  name=$("name").value;
  $("start").disabled=true;
  tick();
};
$("leave").onclick=()=>{
  leaving=true;
  $("leave").disabled=true;
  if(!busy && !ack){clearTimeout(timer);tick();}
};
