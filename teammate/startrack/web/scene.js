const el=(tag,text="",cls="")=>Object.assign(document.createElement(tag),{textContent:text,className:cls});
const stamp=sec=>new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false}).format(sec*1000);
const epoch=text=>Date.parse(text.replace(" ","T")+"+08:00")/1000;
const wrap=deg=>((deg+180)%360+360)%360-180;

export function closeWorkspace(){document.querySelector("#workspace")?.close();}
export function shell(title){
  closeWorkspace();
  const box=el("dialog","","workspace");box.id="workspace";
  const head=el("div","","dialoghead"),heading=el("h2",title),close=el("button","×","close");
  heading.id="workspaceTitle";box.setAttribute("aria-labelledby",heading.id);
  close.setAttribute("aria-label","关闭");close.onclick=()=>box.close();
  head.append(heading,close);box.append(head);
  box.addEventListener("close",()=>box.remove(),{once:true});
  document.body.append(box);box.showModal();
  return box;
}
export async function openScene(item,api,focus){
  const box=shell("卫星运动");
  const note=el("p","正在读取本次查询的轨道…","caption");
  box.append(note);
  let data,land;
  try{
    [data,land]=await Promise.all([api("turns/"+item.id+"/scene"),
      fetch("/startrack/land.json").then(r=>{if(!r.ok)throw Error("地图未加载");return r.json();})]);
  }catch(e){if(box.open)note.textContent=e.message;return;}
  if(!box.open)return;
  const points=item.result.points||[],rows=(item.result.rows||[]).filter(r=>r.sec!=null);
  const selected=new Set(item.result.selected||[]);
  const events=rows.map((r,i)=>({...r,selected:selected.has(i)}));
  const source=data.source.type==="archive"?"历史轨道回算":"公开轨道预报";
  note.textContent=source+" · 北京时间 · 地图为星下点轨迹，按 "+data.step+" 秒采样并插值，显示当前时刻前后 40 分钟的轨迹。";
  const map=el("div","","motion-map"),canvas=el("canvas");
  canvas.setAttribute("aria-label","卫星运动地图，可拖动地图或用时间轴和窗口列表调整");
  canvas.setAttribute("role","img");map.append(canvas);
  const controls=el("div","","map-controls");
  const world=el("button","全局"),closer=el("button","＋"),farther=el("button","−");
  closer.setAttribute("aria-label","放大地图");farther.setAttribute("aria-label","缩小地图");
  controls.append(world,farther,closer);map.append(controls);
  box.append(map);
  const bar=el("div","","playbar"),play=el("button","播放","primary"),clock=el("output","","scene-clock");
  const rate=el("select");rate.setAttribute("aria-label","播放速度");
  for(const v of [10,60,300]){const o=el("option",v+" 倍速");o.value=v;rate.append(o);}rate.value="60";
  bar.append(play,clock,rate);
  const slider=el("input");slider.type="range";slider.min=data.begin;slider.max=data.end;slider.step=1;
  slider.setAttribute("aria-label","轨道时间轴");
  const footer=el("div","","scene-bounds");footer.append(el("span",stamp(data.begin)),el("span",stamp(data.end)));
  const picker=el("select");picker.setAttribute("aria-label","定位拍摄窗口");
  picker.append(el("option","选择拍摄窗口…"));
  events.forEach((r,i)=>{
    const opt=el("option",(r.selected?"推荐 · ":"")+r.target+" · "+r.sat+" · "+r.best);opt.value=i;picker.append(opt);
  });
  const information=el("div","","scene-event");
  box.append(bar,slider,footer);
  if(events.length)box.append(picker);
  box.append(information);
  const credits=el("a","底图 · Natural Earth");
  credits.href="https://www.naturalearthdata.com/about/terms-of-use/";credits.target="_blank";credits.rel="noreferrer";credits.className="caption";
  box.append(credits);
  let time=data.begin,playing=false,last=0,raf=0,zoom=1,cx=0,cy=0,W=1000,H=460,eventIndex=null,pointer=null;
  const ctx=canvas.getContext("2d");
  const scale=()=>W/360*zoom;
  const xy=(lon,lat,k=0)=>[(lon-cx+k*360)*scale()+W/2,(cy-lat)*scale()+H/2];
  function at(track,t){
    const a=data.times;
    let lo=0,hi=a.length-1;
    while(lo+1<hi){const mid=(lo+hi)>>1;if(a[mid]<=t)lo=mid;else hi=mid;}
    if(a.length===1)return track[0];
    const p=track[lo],q=track[hi],f=Math.max(0,Math.min(1,(t-a[lo])/(a[hi]-a[lo])));
    return [p[0]+(q[0]-p[0])*f,wrap(p[1]+wrap(q[1]-p[1])*f),p[2]+(q[2]-p[2])*f];
  }
  function path(ring){
    for(let k=-1;k<=1;k++){
      ctx.beginPath();
      ring.forEach(([lon,lat],i)=>{const [x,y]=xy(lon,lat,k);i?ctx.lineTo(x,y):ctx.moveTo(x,y);});
      ctx.closePath();ctx.fill();ctx.stroke();
    }
  }
  function draw(){
    if(!box.open)return;
    ctx.clearRect(0,0,W,H);ctx.fillStyle="#071e2b";ctx.fillRect(0,0,W,H);
    ctx.lineWidth=.6;ctx.strokeStyle="#1f3b48";
    for(let lon=-360;lon<=540;lon+=30){const [x]=xy(lon,0);ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,H);ctx.stroke();}
    for(let lat=-90;lat<=90;lat+=30){const [,y]=xy(0,lat);ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(W,y);ctx.stroke();}
    ctx.fillStyle="#193f4c";ctx.strokeStyle="#335b69";land.forEach(path);
    const labels=[];
    const event=eventIndex!=null?events[eventIndex]:null;
    for(const [sat,track] of Object.entries(data.tracks)){
      const highlight=event?.sat===sat;
      ctx.strokeStyle=highlight?"#84e2cf":"#587a8b";ctx.globalAlpha=highlight ? .9 : .45;ctx.lineWidth=highlight?1.8:1;
      for(let k=-1;k<=1;k++){
        ctx.beginPath();let prev=null;
        for(let i=0;i<track.length;i++){
          if(Math.abs(data.times[i]-time)>2400){prev=null;continue;}
          const [lat,lon]=track[i],[x,y]=xy(lon,lat,k);
          if(prev==null||Math.abs(prev-lon)>180)ctx.moveTo(x,y);else ctx.lineTo(x,y);
          prev=lon;
        }ctx.stroke();
      }
      ctx.globalAlpha=1;
      const [lat,lon,alt]=at(track,time);
      for(let k=-1;k<=1;k++){
        const [x,y]=xy(lon,lat,k);if(x<-35||x>W+35||y<-20||y>H+20)continue;
        ctx.fillStyle=highlight?"#a7ffea":"#c8d7e1";
        ctx.beginPath();ctx.arc(x,y,highlight?5:3,0,2*Math.PI);ctx.fill();
        ctx.font="12px sans-serif";labels.push({x,y,text:sat,color:highlight?"#a7ffea":"#b1cad6",priority:highlight?1:3});
        if(highlight){
          const target=points.find(p=>p[0]===event.target);
          if(target&&time>=epoch(event.start)&&time<=epoch(event.end)){
            const [tx,ty]=xy(target[2],target[1],k);
            ctx.setLineDash([4,5]);ctx.strokeStyle="#84e2cf";ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(tx,ty);ctx.stroke();ctx.setLineDash([]);
          }
        }
      }
      if(highlight)map.dataset.focusSatellite=sat;
    }
    for(const [name,lat,lon] of points){
      for(let k=-1;k<=1;k++){
        const [x,y]=xy(lon,lat,k);if(x<0||x>W||y<0||y>H)continue;
        ctx.strokeStyle="#ffd4a1";ctx.fillStyle="#ffd4a1";ctx.lineWidth=1.5;
        ctx.beginPath();ctx.arc(x,y,5,0,2*Math.PI);ctx.stroke();
        ctx.font="12px sans-serif";labels.push({x,y,text:name,color:"#ffd4a1",priority:event?.target===name?0:2});
      }
    }
    const occupied=[];
    ctx.font="12px sans-serif";
    for(const label of labels.sort((a,b)=>a.priority-b.priority)){
      const width=ctx.measureText(label.text).width+8,height=18;
      for(const [dx,dy] of [[10,-22],[10,10],[-width-10,-22],[-width-10,10],[10,-43],[10,31],[-width-10,-43],[-width-10,31],[10,53]]){
        const x=label.x+dx,y=label.y+dy;
        if(x<4||x+width>W-4||y<4||y+height>H-4)continue;
        if(occupied.some(r=>x<r[0]+r[2]+3&&x+width+3>r[0]&&y<r[1]+r[3]+3&&y+height+3>r[1]))continue;
        occupied.push([x,y,width,height]);
        ctx.strokeStyle=label.color;ctx.globalAlpha=.6;ctx.lineWidth=.6;
        ctx.beginPath();ctx.moveTo(label.x,label.y);ctx.lineTo(dx>0?x:x+width,y+height/2);ctx.stroke();
        ctx.globalAlpha=1;ctx.fillStyle="#071e2be8";ctx.fillRect(x,y,width,height);
        ctx.fillStyle=label.color;ctx.fillText(label.text,x+4,y+13);
        break;
      }
    }
    clock.value=stamp(time);slider.value=time;
    slider.setAttribute("aria-valuetext",stamp(time));
    if(event){
      const loc=at(data.tracks[event.sat],time),inside=time>=epoch(event.start)&&time<=epoch(event.end);
      information.textContent=(event.selected?"推荐方案":"候选窗口")+" · "+event.target+" · "+event.sat+"\n窗口 "+event.start+" — "+event.end+" · 推荐 "+event.best+"\n当前 "+loc[0].toFixed(3)+"°, "+loc[1].toFixed(3)+"° · 高度 "+loc[2].toFixed(1)+" km"+(inside?" · 在所选拍摄窗口内":"");
      information.classList.toggle("in-window",inside);
    }else information.textContent=Object.keys(data.tracks).length+" 颗卫星 · 浅色点为卫星，金色标记为地面目标。";
  }
  function choose(i){
    eventIndex=i;
    const r=events[i];time=r.sec;picker.value=i;
    const point=points.find(p=>p[0]===r.target);
    if(point){cx=point[2];cy=point[1];zoom=3;}
    pause();draw();
  }
  function pause(){playing=false;play.textContent="播放";cancelAnimationFrame(raf);}
  function animate(ms){
    if(!playing||!box.open)return;
    if(last)time=Math.min(data.end,time+(ms-last)/1000*Number(rate.value));
    last=ms;draw();
    if(time>=data.end)pause();else raf=requestAnimationFrame(animate);
  }
  play.onclick=()=>{
    if(playing){pause();return;}
    if(time>=data.end)time=data.begin;
    playing=true;last=0;play.textContent="暂停";raf=requestAnimationFrame(animate);
  };
  play.disabled=data.begin===data.end;slider.disabled=play.disabled;
  slider.oninput=()=>{pause();time=Number(slider.value);draw();};
  picker.onchange=()=>{if(picker.selectedIndex)choose(Number(picker.value));};
  world.onclick=()=>{zoom=1;cx=0;cy=0;draw();};
  closer.onclick=()=>{zoom=Math.min(8,zoom*1.5);draw();};
  farther.onclick=()=>{zoom=Math.max(1,zoom/1.5);draw();};
  canvas.onpointerdown=e=>{pointer=[e.clientX,e.clientY,cx,cy];canvas.setPointerCapture(e.pointerId);};
  canvas.onpointermove=e=>{if(pointer){cx=wrap(pointer[2]-(e.clientX-pointer[0])/scale());cy=Math.max(-70,Math.min(70,pointer[3]+(e.clientY-pointer[1])/scale()));draw();}};
  canvas.onpointerup=canvas.onpointercancel=()=>pointer=null;
  const observer=new ResizeObserver(()=>{
    W=map.clientWidth;H=Math.max(240,Math.min(440,W*.48));
    const dpi=Math.min(2,devicePixelRatio||1);
    canvas.width=W*dpi;canvas.height=H*dpi;
    canvas.style.width=W+"px";canvas.style.height=H+"px";ctx.setTransform(dpi,0,0,dpi,0,0);draw();
  });
  observer.observe(map);
  box.addEventListener("close",()=>{pause();observer.disconnect();},{once:true});
  const initial=focus??events.findIndex(e=>e.selected);
  if(initial>=0&&events[initial])choose(initial);else if(events.length)choose(0);else draw();
}

