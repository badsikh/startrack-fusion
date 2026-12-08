export function el(tag,text="",cls="") {
  const node=document.createElement(tag);
  node.textContent=text;
  node.className=cls;
  return node;
}
function details(title,cls="meta"){
  const box=el("details","",cls);
  box.append(el("summary",title));
  return box;
}
function download(columns,rows,extra,day) {
  const esc=value=>{
    let s=String(value);
    if (/^\s*[=+\-@\t\r]/.test(s) && !Number.isFinite(Number(s))) s="'"+s;
    return '"'+s.replaceAll('"','""')+'"';
  };
  const cells=[[...columns,...Object.keys(extra)],...rows.map(row=>[...row,...Object.values(extra)])];
  const csv=cells.map(row=>row.map(esc).join(",")).join("\r\n");
  const url=URL.createObjectURL(new Blob(["\uFEFF",csv],{type:"text/csv;charset=utf-8"}));
  const link=el("a");
  link.href=url;
  link.download="星轨-"+day+".csv";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),3000);
}
function table(headers,rows,accent=-1) {
  const wrap=el("div","","tablewrap"), node=el("table");
  wrap.tabIndex=0;
  const line=node.createTHead().insertRow();
  for (const title of headers) line.append(el("th",title));
  const body=node.createTBody();
  for (const cells of rows) {
    const row=body.insertRow();
    cells.forEach((cell,i)=>{
      const td=el("td",cell,i===accent?"em":"");
      td.dataset.label=headers[i];
      row.append(td);
    });
  }
  wrap.append(node);
  return wrap;
}
const shortTime=t=>t.replace("T"," ").slice(0,16);
const formatTime=(value,sameDay)=>sameDay?value.slice(11):value.slice(5);
const degree=x=>Number(x).toFixed(2)+"°";
const stamp=t=>new Date(t*1000).toLocaleTimeString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
function describeSource(s) {
  if (s.type==="archive") return "归档星历（含预报） · "+s.file+" · 10 秒采样，按位置与速度插值";
  return "CelesTrak · SGP4 轨道预报 · 历元 "+shortTime(s.first)+" 至 "+shortTime(s.last)+" · 版本 "+s.file.slice(0,8);
}
export function renderProgress(box,item) {
  const last=item.steps.at(-1);
  const status={stopped:"已停止",failed:"未完成",done:"处理完成"};
  const description=item.status==="running"?
    [last?.label||"等待处理",last?.detail].filter(Boolean).join(" · "):
    status[item.status]+(item.finished?" · "+(item.finished-item.created).toFixed(1)+" 秒":"");
  box.classList.toggle("running",item.status==="running");
  box.querySelector("summary").textContent=description;
  const list=el("div","","steps");
  for(const step of item.steps){
    const line=el("div");
    line.append(el("time",stamp(step.at)),step.label,step.detail?" · "+step.detail:"");
    list.append(line);
  }
  box.querySelector(".steps")?.remove();
  box.append(list);
}

function renderData(container,{result,task,id}) {
  if (result.text) {container.append(el("p",result.text));return;}
  const {mode,day,last,source}=task;
  const rows=result.rows;
  const imaging=["windows","plan","discover"].includes(mode);
  const plan=mode==="plan";
  const selection=new Set(result.selected||[]);
  const shown=plan?rows.filter((_,i)=>selection.has(i)):rows;
  const exportExtra={};
  const title={ground:"地点与环境",track:"卫星轨迹",discover:"可观测候选地点",members:"SCS-01 星座成员",position:"卫星星下点",windows:rows.length+" 个成像窗口",
    plan:shown.length?"推荐观测方案":"无可用方案"}[mode];
  const head=el("div","","topline");
  head.append(el("h2",title));
  container.append(head);
  if(source){
    const actions=el("div","","result-actions");
    const map=el("button","卫星运动","outline");
    map.onclick=()=>document.dispatchEvent(new CustomEvent("startrack:scene",{detail:{id}}));
    actions.append(map);
    if(plan && shown.length){
      const mission=el("button","任务指令与反馈","outline");
      mission.onclick=()=>document.dispatchEvent(new CustomEvent("startrack:mission",{detail:{id}}));
      actions.append(mission);
    }
    container.append(actions);
  }
  if (source) {
    const time=day+" "+task.start+((imaging||mode==="track")?" – "+(last===day?"":last+" ")+task.finish:"");
    const label=source.type==="public"?"公开轨道预报":"归档轨道推算";
    exportExtra["查询时段（北京时间）"]=time;
    exportExtra["轨道数据"]=describeSource(source);
    container.append(el("div",label+" · "+time+" · 北京时间","context"));
    if(source.note) container.append(el("p",source.note,"warning"));
  }
  let headers,format,accent;
  const meta=details("计算依据与数据");
  if(imaging){
    const count=task.targets.length;
    const notes=[];
    if(mode==="discover") notes.push("筛选 "+result.poolCount+" 个候选地点，命中 "+new Set(rows.map(r=>r.target)).size+" 个。仅限所选目标池。");
    if(task.exclude?.length)notes.push("已排除 "+task.exclude.join("、"));
    if(task.weather)notes.push((task.assume_cloud!=null?"模拟云量 "+task.assume_cloud+"%":"小时云量估计")+(task.cloud!=null?" · 上限 "+task.cloud+"%":" · 未设上限")+"。按推荐时刻所在整点取值，超过 80% 标为高云量。");
    if(task.motion||task.link)notes.push("模拟转向 · 按备份速度 "+result.speed.toFixed(3)+"°/秒，以离轴角估算往返转向时间，每次拍后回正。");
    const camera=task.warmup!=null||task.cooldown!=null;
    if(camera)notes.push("模拟相机 · 提前 "+(task.warmup||0)+" 秒开机，拍后 "+(task.cooldown||0)+" 秒关机，可与转向重叠。");
    if(task.link)notes.push("要求拍前和拍后各有通信机会。使用备份站址和最低仰角，20 秒采样，取最近的完整可见时段，排程时同站异星不可重叠，同星可合并通信。未核验带宽或外部占用。");
    if(plan)notes.push(task.ga?"遗传算法近似搜索，不能保证最优。":"整数规划 · 在各窗口的建议时刻之间择优。");
    if(notes.length)exportExtra["计算说明"]=notes.join(" ");
    for(const n of notes)container.append(el("div",n,"caption"));
    const constraints="离轴角 ≤ "+task.angle+"° · 太阳高度角 ≥ "+task.sun+"°";
    exportExtra["条件"]=constraints;
    container.append(el("div",result.satCount+" 颗成像星 · "+constraints,"caption"));
    headers=["目标","卫星","窗口开始","窗口结束","建议时刻","离轴角","太阳高度角"];
    if(task.weather)headers.push("云量");
    format=(r,full=false)=>{
      const time=x=>full?x:formatTime(x,day===last);
      return [r.target,r.sat,time(r.start),time(r.end),time(r.best),degree(r.angle),degree(r.sun),...(task.weather?[r.cloud+"%"+(r.cloud>80?" · 高云量":"")]:[])];
    };
    accent=4;
    if (plan && shown.length) {
      const pick=el("div","","recommend");
      const best=shown[0];
      pick.append(el("strong",task.repeat?"连续观测 · "+shown.length+" 次":count===1?best.target+" · "+best.sat+" · 约 "+formatTime(best.best,day===last):
        "覆盖 "+shown.length+" / "+count+" 个目标"));
      pick.append(el("p",task.repeat?"在约束内优先增加观测次数，同星间隔至少 "+task.gap+" 秒。":task.ga?"优先覆盖更多目标，再降低总离轴角。":count===1?"该时刻的离轴角为 "+degree(best.angle)+"，在达标窗口中最接近垂直俯拍。":
        "同星拍摄至少间隔 "+task.gap+" 秒。优先覆盖最多目标，再选择总离轴角最小的组合。"));
      container.append(pick);
    }
    const missed=task.targets.filter(k=>!shown.some(row=>row.target===k));
    for(const name of missed){
      const reason=rows.some(r=>r.target===name)?"未入选，请核对同星间隔、转向及通信冲突。":"当前条件下无符合要求的窗口。";
      container.append(el("p",name+" · "+reason,"warning"));
    }
    if(result.rejected?.length){
      const box=details("查看筛除的 "+result.rejected.length+" 个窗口");
      box.append(table([...headers,"筛除原因"],result.rejected.map(r=>[...format(r),r.why])));
      container.append(box);
    }
    if(plan&&shown.length&&(task.motion||task.link)){
      const box=details("模拟动作时序 · 供人工审核");
      const fields=["目标","卫星","开始转向","成像参考时刻","预计回正",...(camera?["模拟开机","模拟关机"]:[]),...(task.link?["拍前上注机会","拍后下传机会"]:[])];
      const sequence=shown.map(r=>[r.target,r.sat,r.prepare,r.best,r.reset,...(camera?[r.cameraOn,r.cameraOff]:[]),...(task.link?[r.up,r.down]:[])]);
      const save=el("button","导出审核表");
      save.onclick=()=>download(fields,sequence,{...exportExtra,"用途":"模拟时序，仅供审核"},day);
      box.append(el("p","按瞬时成像估算，未给定相机参数时省略开关机，未计姿态稳定时间及外部占用。不会发送指令。"),table(fields,sequence),save);
      container.append(box);
    }
    const locations=result.points.map(([name,lat,lon])=>name+" ("+lat.toFixed(4)+"°, "+lon.toFixed(4)+"°)"+(result.pointSources?.[name]?" · "+result.pointSources[name]:"")).join(" · ");
    exportExtra["目标（纬度, 经度）"]=locations;
    if(plan && count>1)exportExtra["同星间隔假设（秒）"]=task.gap;
    meta.append(el("p",locations),el("p","按 WGS84 估算，未指定地形时默认高度 0 米。光照使用 DE421。每个窗口按秒搜索，建议时刻取离轴角最小值。"));
    if(plan && count>1)meta.append(el("p","仅在各窗口的建议时刻中分配目标。同星间隔是规划假设。"));
  } else if(mode==="ground"){
    headers=["地点","纬度 (°)","经度 (°)",...(task.weather?["北京时间","云量"]:[])];
    format=r=>[r.target,r.lat.toFixed(6),r.lon.toFixed(6),...(task.weather?[r.hour+":00",r.cloud+"%"]:[])];
    exportExtra["来源"]=[...new Set(rows.map(r=>r.target+" · "+r.label))].join(" / ");
    container.append(el("p",exportExtra["来源"],"caption"));
  } else if(mode==="track"){
    headers=["卫星","北京时间","纬度 (°)","经度 (°)","高度 (km)","地固 X (km)","Y (km)","Z (km)"];
    format=r=>[r.sat,r.time,r.lat.toFixed(5),r.lon.toFixed(5),r.alt.toFixed(3),...r.xyz];
    container.append(el("p",rows.length+" 个轨迹点，间隔 "+(task.step||60)+" 秒，含结束时刻。","caption"));
  } else if(mode==="members"){
    headers=["卫星","NORAD ID","角色"];
    format=r=>[r.sat,r.id,r.role];
    exportExtra["数据源"]="SCS-01 项目清单";
  } else {
    headers=["卫星","纬度 (°)","经度 (°)","高度 (km)"];
    format=r=>[r.sat,r.lat.toFixed(4),r.lon.toFixed(4),r.alt.toFixed(2)];
  }
  const sources=JSON.stringify(result.pointSources||{} )+(exportExtra["来源"]||"");
  const refs=el("div","","caption");
  for(const [key,url] of [["GeoNames","https://www.geonames.org/"],["Open-Meteo","https://open-meteo.com/"],["Wikidata","https://www.wikidata.org/wiki/Q223207"],["CC BY 4.0","https://creativecommons.org/licenses/by/4.0/"]]){
    if(key==="CC BY 4.0"?!(sources.includes("GeoNames")||sources.includes("Open-Meteo")):!sources.includes(key))continue;
    const a=el("a",key);
    a.href=url;a.target="_blank";a.rel="noreferrer";refs.append(a," ");
  }
  if(refs.childElementCount)(mode==="ground"?container:meta).append(refs);
  if (shown.length) {
    if(shown.length>100)container.append(el("p","预览前 100 条，CSV 包含全部结果。","caption"));
    const rendered=table(headers,shown.slice(0,100).map(row=>format(row)),accent);
    if(imaging){
      rendered.querySelectorAll("tbody tr").forEach((tr,i)=>{
        const r=shown[i],b=el("button",formatTime(r.best,day===last),"time-link");
        b.title="在地图定位此窗口";
        b.onclick=()=>document.dispatchEvent(new CustomEvent("startrack:scene",{detail:{id,focus:rows.indexOf(r)}}));
        tr.children[4].replaceChildren(b);
      });
    }
    container.append(rendered);
    const button=el("button","导出 CSV");
    button.onclick=()=>download(headers,shown.map(r=>format(r,true)),exportExtra,day||"星座成员");
    head.append(button);
  }
  if (plan && rows.length>shown.length) {
    const alternative=details("查看全部 "+rows.length+" 个候选窗口");
    alternative.append(table(headers,rows.map(row=>format(row)),accent));
    container.append(alternative);
  }
  if(source) {
    meta.append(el("p",describeSource(source)));
    container.append(meta,el("div",imaging?(task.weather?"已使用小时云量估计。":"未筛选天气。")+(task.motion||task.link?"已加入模拟转向约束。":"未核验实际机动能力。")+"载荷状态与外部任务占用未知。":
      "星下点为 WGS84 坐标估算值。","caption"));
  } else if(mode==="members")container.append(el("div","来源 · 随包星座清单","caption"));
}
export function turn(item) {
  const article=el("article","","turn");
  const stages=details("处理过程","progress");
  renderProgress(stages,item);
  article.append(el("div",item.question,"question"),stages);
  const body=el("div","","answer");
  if(item.result)renderData(body,item);
  if(item.error)body.append(el("p",item.error.replace("“数据范围”","“可查询日期”"),"warning"));
  article.append(body);
  return article;
}
