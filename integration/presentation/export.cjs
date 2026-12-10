/* Evidence-driven presentation adapter for the original shared pptx skill. */
const fs=require('fs'),path=require('path'),pptxgen=require('pptxgenjs');
const {applyTheme}=require('./apply_theme');
const dir=process.argv[2],r=JSON.parse(fs.readFileSync(path.join(dir,'evidence.json'),'utf8'));
const pres=new pptxgen();pres.layout='LAYOUT_WIDE';pres.author='Startrack';pres.subject='本次遥测诊断的可追溯证据';pres.title=r.title;pres.lang='zh-CN';
const THEME={name:'Startrack Evidence',headFontFace:'Microsoft YaHei',bodyFontFace:'Microsoft YaHei',colors:{dk1:'E4F1EF',lt1:'0C1822',dk2:'9DB4BE',lt2:'152631',accent1:'83E6CB',accent2:'E8C789',accent3:'E99289',accent4:'91BBCB',accent5:'A8BDAB',accent6:'CCB7D4',hlink:'83E6CB',folHlink:'A8BDAB'}};
pres.theme={headFontFace:THEME.headFontFace,bodyFontFace:THEME.bodyFontFace};const C=pres.SchemeColor;
pres.defineSlideMaster({title:'EVIDENCE',background:{color:C.background1},objects:[{placeholder:{options:{name:'title',type:'title',x:.65,y:.5,w:12,h:.7,fontSize:32,bold:true,color:C.text1,margin:0}}},{text:{text:'STARTRACK  /  '+r.source.satellite+'  /  '+({archive:'历史遥测',synthetic:'模拟遥测',uploaded:'导入遥测'}[r.source.kind]||'来源待核实'),options:{x:.65,y:7,w:10,h:.2,fontSize:10,color:C.text2,isTextBox:true,margin:0}}}],slideNumber:{x:12.05,y:7,w:.45,h:.2,fontSize:10,color:C.text2}});
function slide(title,section){pres.addSection({title:section});const s=pres.addSlide({masterName:'EVIDENCE',sectionTitle:section});s.addText(title,{placeholder:'title'});s.addNotes('数据来源：'+r.source.label+'；'+r.source.start+' 至 '+r.source.end+'（北京时间）。\n算法：'+r.algorithm+'\n原配置 SHA-256：'+r.configSha256);return s;}
function text(s,t,x,y,w,h,size=18,color=C.text1){s.addText(String(t),{x,y,w,h,fontSize:size,color,margin:0,breakLine:false,isTextBox:true,valign:'mid'});}
function panel(s,x,y,w,h){s.addShape(pres.ShapeType.roundRect,{x,y,w,h,rectRadius:.12,fill:{color:C.background2},line:{color:C.background2},radius:.12});}
let s=slide(r.title,'数据与范围');
text(s,r.source.label,.7,1.5,11.8,.55,22,C.accent1);
text(s,r.source.start+'  →  '+r.source.end+'\n北京时间 · '+r.source.satellite,.7,2.3,11.8,.8,18,C.text2);
const stats=[['时间点',r.source.samples],['数据参数',r.dataColumns],['判据覆盖率',String(r.health.coverage_ratio)+'%']];
stats.forEach(([label,val],i)=>{const x=.7+i*4.05;panel(s,x,3.55,3.7,1.65);text(s,label,x+.25,3.8,3.2,.35,16,C.text2);text(s,val,x+.25,4.35,3.2,.55,34,C.accent1)});
text(s,r.source.kind==='synthetic'?'教学模拟数据，不代表真实卫星故障或健康状态。':'按所选数据范围诊断，不代表当前实时运行状态。',.7,5.8,11.8,.6,18,C.accent2);
s=slide('评价范围与证据条件','判据与边界');
const evaluated=r.metrics.filter(m=>m.status!=='未评价').length,abnormal=r.metrics.filter(m=>m.abnormal>0).length;
[['具备判据',evaluated],['未评价',r.metrics.length-evaluated],['存在异常样本',abnormal]].forEach(([label,val],i)=>{const x=.7+i*4.05;panel(s,x,1.65,3.7,1.6);text(s,label,x+.25,1.9,3.2,.4,16,C.text2);text(s,val,x+.25,2.5,3.2,.5,32,i===2?C.accent2:C.accent1)});
text(s,r.health.score==null?'未形成整体健康评分':'评分仅适用于已满足证据条件的评价范围',.7,3.85,11.8,.6,26,C.accent2);
text(s,'未评价不等于正常；量程判读不等于载荷、机动与任务占用已核验。',.7,4.7,11.8,.65,19);
text(s,r.qualityGate?.reasons?.join('；')||r.health.formalAssessment||'详细判据和证据见同任务 PDF 与 evidence.json。',.7,5.55,11.8,.8,16,C.text2);
s=slide('关键参数判读','参数证据');
if(r.metrics.length){const rows=[['参数','名称','范围','判读'],...r.metrics.slice(0,7).map(m=>[m.code,m.name,`${Number.isFinite(m.min)?Number(m.min.toFixed(3)):m.min} ～ ${Number.isFinite(m.max)?Number(m.max.toFixed(3)):m.max}`,m.status])];s.addTable(rows,{x:.7,y:1.6,w:11.9,h:4.65,colW:[1.8,4.3,3.5,2.3],fontFace:'+mn-lt',fontSize:15,color:C.text1,fill:C.background2,border:{color:'29414B',pt:.7},margin:.13,rowH:.5,autoPage:false});text(s,'仅列前 7 项。完整参数、异常样本数与判据来源见 telemetry.xlsx。',.7,6.4,11.8,.3,12,C.text2)}else{panel(s,.7,1.8,11.9,3.2);text(s,'当前数据中没有可评价的分系统数值样本',1.1,2.3,11,.8,25,C.accent2);text(s,'该结果为证据不足，不构成正常或异常判定。',1.1,3.45,11,.6,19)}
(r.charts||[]).slice(0,2).forEach((c,i)=>{s=slide(c.name,'趋势 '+(i+1));const valid=c.values.map((v,j)=>({v,t:String(c.times[j])})).filter(x=>Number.isFinite(x.v));s.addChart(pres.ChartType.line,[{name:c.code,labels:valid.map(x=>x.t.slice(-8)),values:valid.map(x=>x.v)}],{x:.7,y:1.65,w:11.9,h:4.6,showTitle:true,title:c.code,showLegend:false,showValue:false,chartColors:['83E6CB'],showBorder:false,showCatName:false,catAxisLabelFontFace:'+mn-lt',valAxisLabelFontFace:'+mn-lt',titleFontFace:'+mj-lt',titleColor:C.text1,catAxisLabelColor:C.text2,valAxisLabelColor:C.text2,catAxisLabelFontSize:11,valAxisLabelFontSize:11,catAxisLabelFrequency:Math.max(1,Math.floor(valid.length/5)),valGridLine:{color:'29414B',size:.6},catGridLine:{style:'none'},showMarker:false,lineSize:2,chartArea:{fill:{color:C.background1}},plotArea:{fill:{color:C.background1}}});text(s,`${c.times[0]} → ${c.times.at(-1)} · 结果展示采样；完整输入范围见数据页`,.7,6.4,11.8,.35,12,C.text2)});
s=slide('结论边界与交付物','结论与归档');
const limits=[...(r.limitations||[]).slice(0,3),'本文件用于汇报；详细诊断结论与建议见 report.pdf。','任务包包含本次结果、数据来源、报告与 SHA-256 清单。'];
limits.slice(0,5).forEach((line,i)=>{panel(s,.7,1.55+i*.93,.5,.5);text(s,String(i+1),.82,1.62+i*.93,.25,.3,16,C.accent1);text(s,line,1.5,1.5+i*.93,10.9,.72,16)});
s.addNotes(fs.readFileSync(path.join(dir,'report.md'),'utf8'));
(async()=>{const dest=path.join(dir,'briefing.pptx');await pres.writeFile({fileName:dest});await applyTheme(dest,THEME);console.log(dest)})().catch(e=>{console.error(e.message);process.exit(1)});
