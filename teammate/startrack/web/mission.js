import {shell} from "./scene.js?v=1.2.1";
const el=(tag,text="",cls="")=>Object.assign(document.createElement(tag),{textContent:text,className:cls});
const fmt=s=>new Date(s*1000).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
function download(value,name){
  const u=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:"application/json;charset=utf-8"}));
  const a=el("a");a.href=u;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(u),2000);
}
const states={submitted:"已提交 · 模拟",validating:"校验中 · 模拟",accepted:"接收成功 · 模拟",rejected:"接收失败 · 模拟",timeout:"回执超时 · 模拟",unknown:"接收状态未知"};
export async function openMission(item,api){
  const box=shell("任务指令与反馈");
  const loading=el("p","正在生成任务预览…","caption");
  box.append(loading);
  let review,history;
  try{[review,history]=await Promise.all([api("turns/"+item.id+"/mission"),api("turns/"+item.id+"/submissions")]);}
  catch(e){if(box.open)loading.textContent=e.message;return;}
  if(!box.open)return;
  loading.textContent="规划已完成 · "+review.summary.count+" 项任务 · "+(review.summary.source_type==="archive"?"历史回算":"公开轨道预报");
  box.append(el("p",review.transport.message,"simulation-note"));
  const jobs=review.packet.uplink_packet.data.task_list;
  const list=el("div","","mission-list");
  for(const j of jobs){
    const c=el("div","","mission-card");
    c.append(el("strong",j.location+" · "+j.sat_id),
      el("p","推荐时刻 "+new Date(j.recommended_time).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false})+"（北京时间）"),
      el("p","目标 "+j.LLA[0].toFixed(6)+"°, "+j.LLA[1].toFixed(6)+"° · 高度 "+(j.LLA[2]??"未知")+" m · 离轴角 "+j.off_nadir_degrees.toFixed(2)+"°","caption"));
    list.append(c);
  }
  box.append(list);
  if(review.superseded)box.append(el("p","此方案已被后续排程替代。可查看旧回执，请到最新方案提交。","warning"));
  const constraints=el("p","任务沿用本轮结果中的地点、日期和约束。修改需求请回到对话重新排程，新结果会生成独立版本。","caption");
  const details=el("details","","meta"),summary=el("summary","查看结构化任务与约束");
  const pre=el("pre",JSON.stringify(review.packet,null,2),"packet");
  details.append(summary,pre);
  const save=el("button","导出任务 JSON","outline");
  save.onclick=()=>download(review.packet,"星轨-任务-"+item.id+".json");
  box.append(constraints,details,save);
  const form=el("form","","submission-form"),label=el("label","模拟接收结果"),scenario=el("select");
  scenario.setAttribute("aria-label","模拟接收结果");
  for(const [value,text] of [["accept","正常接收"],["reject","拒绝 · 卫星资源占用"],["timeout","超时 · 无回执"]]){
    const o=el("option",text);o.value=value;scenario.append(o);
  }
  label.append(scenario);
  const confirmation=el("label","","confirm-task"),check=el("input");
  check.type="checkbox";check.required=true;
  confirmation.append(check,"我已核对该方案，同意提交到本机模拟端");
  const send=el("button","提交至模拟端","primary");send.type="submit";send.disabled=true;
  const error=el("p","","warning");error.setAttribute("role","alert");
  form.append(label,confirmation,send,error);
  const log=el("section","","receipt-history");log.setAttribute("aria-label","提交记录");
  box.append(form,log);
  let busy=false,timer=null,pending=null;
  const active=()=>history.some(r=>["submitted","validating"].includes(r.status));
  function controls(){send.disabled=review.superseded||!check.checked||busy||active();scenario.disabled=review.superseded||busy||active();check.disabled=review.superseded||busy||active();}
  check.onchange=controls;
  scenario.onchange=()=>{pending=null;};
  function render(){
    log.replaceChildren(el("h3","提交记录"));
    if(!history.length)log.append(el("p","尚未提交。规划完成后需要在此单独确认。","caption"));
    for(const r of history){
      const card=el("article","","receipt "+r.status);
      card.dataset.submissionId=r.id;card.dataset.status=r.status;
      card.append(el("strong",states[r.status]||r.status),el("p","提交编号 "+r.id,"caption"));
      const timeline=el("ol");
      for(const event of r.events)timeline.append(el("li",fmt(event.at)+" · "+event.message));
      card.append(timeline);
      if(r.status==="accepted")card.append(el("p","这是本机模拟回执，卫星拍摄执行状态仍未知。","caption"));
      if(r.code)card.append(el("p",r.code,"caption"));
      const exportReceipt=el("button","导出回执");
      exportReceipt.onclick=()=>{const {owner,...publicReceipt}=r;download(publicReceipt,"星轨-回执-"+r.id+".json");};
      card.append(exportReceipt);log.append(card);
    }
    controls();
  }
  async function refresh(){
    if(!box.open)return;
    try{
      history=await api("turns/"+item.id+"/submissions");
      if(!box.open)return;render();
      if(active())timer=setTimeout(refresh,650);
    }catch(e){if(box.open){error.textContent="暂时无法读取回执，请重新打开面板核对。"+e.message;}}
  }
  form.onsubmit=async e=>{
    e.preventDefault();if(review.superseded||!check.checked||busy||active())return;
    busy=true;error.textContent="";controls();
    pending??={id:crypto.randomUUID(),revision:review.revision,scenario:scenario.value,confirmed:true,mode:"simulation"};
    try{
      const r=await api("turns/"+item.id+"/submissions","POST",pending);
      if(!box.open)return;
      pending=null;check.checked=false;history=[r,...history.filter(x=>x.id!==r.id)];render();
      timer=setTimeout(refresh,300);
    }catch(e){if(box.open)error.textContent=e.message+" 若连接中断，可重新点击提交，系统会使用同一请求编号。";}
    finally{busy=false;if(box.open)controls();}
  };
  box.addEventListener("close",()=>clearTimeout(timer),{once:true});
  render();if(active())refresh();
}

