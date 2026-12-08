import {openScene,closeWorkspace} from "./scene.js?v=1.2.1";
import {openMission} from "./mission.js?v=1.2.1";
import {el,turn,renderProgress} from "./result.js?v=1.2.1";
const $=id=>document.getElementById(id);
const input=$("input"), thread=$("thread"), panel=$("panel"), login=$("loginBox");
const authKey="qwenpaw_auth_token";
let sid,items=[],timer,revision=0,sending=false,resume=null;
const current=()=>items.at(-1);
const token=()=>localStorage.getItem(authKey);
function buttons(){
  const running=current()?.status==="running";
  $("send").disabled=sending || !input.value.trim();
  $("send").hidden=running;
  $("stop").hidden=!running;
  $("account").textContent=token()?"退出":"登录";
}
function notice(msg,action){
  const node=$("notice");
  node.hidden=!msg;
  node.replaceChildren(msg||"");
  if(action){
    const button=el("button","重试");
    button.onclick=()=>authenticated(action);
    node.append(button);
  }
}
async function api(path,method="GET",payload){
  const headers={"X-Agent-Id":"guihua"};
  if(token()) headers.Authorization="Bearer "+token();
  if(payload)headers["Content-Type"]="application/json";
  const link=path.startsWith("auth/")?path:"startrack/"+path;
  const response=await fetch("/api/"+link,{method,headers,cache:"no-store",
    body:payload&&JSON.stringify(payload), signal:AbortSignal.timeout(path.endsWith("/scene")?85000:40000)});
  if(response.status===401){
    localStorage.removeItem(authKey);
    buttons();
    throw Error("登录已失效，请重新登录。");
  }
  const data=await response.json().catch(()=>null);
  if(!response.ok || !data) {
    const message=typeof data?.detail==="string"&&/[\u4e00-\u9fff]/.test(data.detail)?data.detail:"服务请求失败（"+response.status+"）";
    const err=Error(message);
    err.code=response.status;
    throw err;
  }
  return data;
}
function errorText(err){
  return err.name==="TypeError"||err.name==="TimeoutError"?"连接中断，请检查网络后重试。":err.message;
}
function authenticated(fn){
  if(token())return fn();
  resume=fn;
  login.showModal();
  $("password").focus();
}
document.querySelectorAll(".close").forEach(b=>b.onclick=()=>b.closest("dialog").close());
login.onclose=()=>{resume=null;$("password").value="";$("loginError").textContent="";};
$("loginForm").onsubmit=async e=>{
  e.preventDefault();
  const btn=e.target.querySelector(".primary");
  btn.disabled=true;
  try{
    const data=await api("auth/login","POST",{username:$("username").value,password:$("password").value});
    if(!login.open)return;
    if(!data.token)throw Error("账号认证不可用");
    localStorage.setItem(authKey,data.token);
    buttons();
    const fn=resume;
    login.close();
    if(fn)fn();
  }catch(err){$("loginError").textContent=err.name==="TypeError"?errorText(err):"登录失败，请检查账号和密码。";}
  finally{btn.disabled=false;}
};
$("account").onclick=async()=>{
  if(!token())return authenticated(()=>{if(location.hash)navigate();});
  try{await api("auth/revoke-token","POST",{});}catch(err){
    if(token()){notice(errorText(err));return;}
  }
  localStorage.removeItem(authKey);
  fresh();
};
window.addEventListener("storage",e=>{if(e.key===authKey)fresh();});
function setText(text,focus=true){
  input.value=text;
  input.style.height="auto";
  input.style.height=input.scrollHeight+"px";
  buttons();
  if(focus)input.focus();
}
input.oninput=()=>setText(input.value,false);
function clearView(){
  closeWorkspace();
  clearTimeout(timer);
  revision++;
  if(panel.open)panel.close();
  items=[];
  sending=false;
  thread.replaceChildren();
  notice();
  document.body.classList.add("home");
  input.placeholder="输入地点、时间和观测需求…";
  setText("",false);
}
function fresh(){
  sid=crypto.randomUUID();
  history.replaceState(null,"",location.pathname);
  clearView();
}
$("fresh").onclick=fresh;
function lastTools(){
  thread.querySelector(".tools")?.remove();
  const item=current();
  if(!item?.error||item.status==="running")return;
  const actions=el("div","","tools");
  const retry=el("button","编辑后重试","action");
  retry.onclick=()=>setText(item.question);
  actions.append(retry);
  thread.lastElementChild.append(actions);
}
function showThread(){
  document.body.classList.remove("home");
  input.placeholder="继续追问，或调整地点、时间与约束…";
  lastTools();
  buttons();
  thread.lastElementChild?.scrollIntoView({block:"start"});
}
function update(item){
  if(current()?.id!==item.id || current().status!=="running")return;
  items[items.length-1]=item;
  const old=thread.lastElementChild;
  const progress=old.querySelector(".progress");
  if(item.status==="running"){
    renderProgress(progress,item);
  }else{
    clearTimeout(timer);
    const next=turn(item);
    next.querySelector(".progress").open=progress.open;
    const visible=old.getBoundingClientRect().top<$("dock").getBoundingClientRect().top;
    old.replaceWith(next);
    lastTools();
    buttons();
    if(visible)next.scrollIntoView({block:"start"});
  }
}
async function poll(version=revision,failures=0){
  if(version!==revision||current()?.status!=="running")return;
  clearTimeout(timer);
  const key=current().id;
  try{
    const item=await api("turns/"+key);
    if(version!==revision||current()?.id!==key)return;
    notice();
    update(item);
    if(item.status==="running")timer=setTimeout(()=>poll(version),800);
  }catch(err){
    if(version!==revision)return;
    if(token()&&!err.code&&failures<3){
      notice("暂时失去连接，正在恢复任务进度…");
      timer=setTimeout(()=>poll(version,failures+1),2000*(failures+1));
    }else notice(errorText(err),()=>openSession(sid));
  }
}
async function openSession(id){
  clearView();
  sid=id;
  history.replaceState(null,"","#"+sid);
  const version=revision;
  sending=true;
  buttons();
  try{
    const list=await api("conversations/"+sid);
    if(version!==revision)return;
    if(!list.length){fresh();return;}
    items=list;
    items.forEach(i=>thread.append(turn(i)));
    showThread();
    poll();
  }catch(err){if(version===revision)notice(errorText(err),()=>openSession(id));}
  finally{if(version===revision){sending=false;buttons();}}
}
async function send(payload){
  if(sending||current()?.status==="running")return;
  const version=revision;
  sending=true;
  buttons();
  notice();
  history.replaceState(null,"","#"+sid);
  try{
    const item=await api("conversations/"+sid,"POST",payload);
    if(version!==revision)return;
    if(input.value.trim()===payload.question)setText("",false);
    items.push(item);
    thread.append(turn(item));
    showThread();
    poll();
  }catch(err){
    if(version!==revision)return;
    if(err.code===409){
      await openSession(sid);
      setText(payload.question);
      notice(errorText(err));
    }else notice(errorText(err),()=>send(payload));
  }finally{if(version===revision){sending=false;buttons();}}
}
function ask(question){
  if(!question||sending||current()?.status==="running")return;
  const payload={question,action:"ask",id:crypto.randomUUID(),parent:current()?.id||null};
  authenticated(()=>send(payload));
}
$("composer").onsubmit=e=>{e.preventDefault();ask(input.value.trim());};
input.onkeydown=e=>{
  if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
    e.preventDefault();ask(input.value.trim());
  }
};
$("stop").onclick=async()=>{
  const id=current().id;
  try{update(await api("turns/"+id+"/stop","POST",{}));}
  catch(err){notice(errorText(err));}
};
function openPanel(title){
  $("panelTitle").textContent=title;
  const body=el("div");
  $("panelBody").replaceChildren(body);
  body.textContent="正在读取…";
  panel.showModal();
  return body;
}
$("recent").onclick=()=>authenticated(async()=>{
  const body=openPanel("历史对话");
  try{
    const list=await api("conversations");
    body.textContent=list.length?"":"还没有保存的对话。";
    for(const row of list){
      const line=el("div","","historyRow");
      const open=el("button",row.title),remove=el("button","删除");
      open.append(el("small",new Date(row.time*1000).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"})));
      open.onclick=()=>openSession(row.sid);
      remove.onclick=async()=>{
        if(!confirm("删除整段对话？删除后无法恢复。"))return;
        try{
          await api("conversations/"+row.sid,"DELETE");
          line.remove();
          if(sid===row.sid)fresh();
        }catch(err){alert(errorText(err));}
      };
      line.append(open,remove);
      body.append(line);
    }
  }catch(err){body.textContent=errorText(err);}
});
$("coverage").onclick=()=>authenticated(async()=>{
  const body=openPanel("可查询日期");
  try{
    const info=await api("coverage");
    body.replaceChildren(el("p","只有下列日期有轨道数据，可计算拍摄机会和卫星位置。点选日期会填入提问框，时间均为北京时间。","dateIntro"));
    const clock=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Shanghai"});
    const relative=new Map(["今天","明天","后天"].map((name,i)=>[clock.format(Date.now()+i*86400000),name]));
    function days(label,help,list){
      const section=el("section","","dateGroup");
      body.append(section);
      section.append(el("h3",label),el("p",help,"caption"));
      let year,grid;
      for(const date of list){
        const [y,m,d]=date.split("-");
        if(year!==y){
          year=y;
          grid=el("div","","dateGrid");
          section.append(el("div",y+" 年","dateYear"),grid);
        }
        const b=el("button",Number(m)+"月"+Number(d)+"日","day");
        b.setAttribute("aria-label",date);
        if(relative.has(date))b.append(el("small",relative.get(date)));
        if(input.value.includes(date))b.classList.add("chosen");
        b.onclick=()=>{
          const text=input.value.trimStart();
          const existing=/(?:\d{4}-\d{1,2}-\d{1,2}|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]?|今天|明天|后天|昨天|前天)/;
          panel.close();
          setText(existing.test(text)?text.replace(existing,date):date+" "+text);
        };
        grid.append(b);
      }
      return section;
    }
    const recent=info.public.days;
    const group=days("近期规划",recent.length?"根据公开轨道预测，可跨日查询，单次最长 72 小时。":"暂时没有可用日期。",recent);
    if(info.public.note)group.append(el("p",info.public.note,"warning"));
    const past=Object.keys(info.archives).sort();
    days("历史回查",past.length?"用保存的轨道数据回算，每次只能查一天。":"暂无历史数据。",past);
    body.append(el("p","查询海拔或云量时会向 Open-Meteo 或指定的彩云服务发送坐标。若配置了高德，未收录的地名会提交给高德查询。","caption"));
  }catch(err){body.textContent=errorText(err);}
});
document.addEventListener("startrack:scene",e=>{
  const item=items.find(i=>i.id===e.detail.id);
  if(item)authenticated(()=>openScene(item,api,e.detail.focus));
});
document.addEventListener("startrack:mission",e=>{
  const item=items.find(i=>i.id===e.detail.id);
  if(item)authenticated(()=>openMission(item,api));
});
function navigate(){
  const id=location.hash.slice(1);
  if(/^[\da-f-]{36}$/.test(id)){
    sid=id;
    authenticated(()=>openSession(id));
  }else fresh();
}
window.addEventListener("hashchange",navigate);
buttons();
navigate();

