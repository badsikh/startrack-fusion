"""Run Taiyi's original fixed specialist report generators on the actual tool output."""
import importlib.util,json,os,sys,tempfile,zipfile
from pathlib import Path
from datetime import datetime,timezone
from zoneinfo import ZoneInfo

def export_specialist(dest,result):
 kind=result['analysis']
 if kind not in ('battery_aging','solar_degradation','battery_balance'):return
 raw=json.loads(json.dumps(result.get('raw') or {}))
 if kind=='battery_balance' and isinstance(raw.get('full_data'),dict):raw['full_data']=raw['full_data'].get('完整数据',[])
 ws=Path(os.environ['QWENPAW_WORKING_DIR'])/'workspaces/taiyi'
 business={'battery_aging':'battery_aging_assessment','solar_degradation':'solar_degradation_assessment','battery_balance':'battery_balance_analysis'}[kind]
 status={'business':business,'source':result['source']['kind']}
 if kind=='solar_degradation' and raw.get('key_parameters',{}).get('数据质量',{}).get('有效证据点数',0)>=2:
  status.update(status='not_applicable',reason='原包此固定模板仅用于少于两个有效证据点的受限态；本次证据充足，使用完整算法结果和通用六部分报告。')
  (dest/'specialist-status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2));return
 if kind=='battery_aging' and '总体统计' not in raw.get('key_parameters',{}):
  status.update(status='not_applicable',reason='上游未产出有效工况统计，不调用固定报告模板。')
  (dest/'specialist-status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2));return
 meta={'satellite':result['source']['satellite'],'task_id':{'battery_aging':'Q11','solar_degradation':'Q12','battery_balance':'Q19'}[kind],'diagnosis_function':'solar_array_degradation_assessment' if kind=='solar_degradation' else business,'input_time':{'start_time':result['source']['start'],'end_time':result['source']['end']},'data_time':raw['key_parameters'].get('数据时间',{'start_time':result['source']['start'],'end_time':result['source']['end']})}
 with tempfile.TemporaryDirectory(prefix='startrack-specialist-') as temp:
  temp=Path(temp);payload=temp/'input.json';payload.write_text(json.dumps({'meta':meta,'raw_result':raw},ensure_ascii=False))
  skill=ws/'skills'/business
  template=temp/'template.md';body=((ws/'templates/specialist_diagnostic_reports/蓄电池平衡专科诊断报告模板.md') if kind=='battery_balance' else skill/'templates/report.md').read_text();marker={'synthetic':'模拟遥测，仅用于教学验证；不代表真实卫星状态。','archive':'原备份历史遥测，不是实时状态。','uploaded':'用户导入遥测，需核实数据来源与单位。'}[result['source']['kind']]
  template.write_text(body.replace('\n','\n\n> 数据标识：'+marker+'\n',1))
  script=skill/('scripts/generate_battery_balance_report.py' if kind=='battery_balance' else 'scripts/generate_report.py')
  sys.path.insert(0,str(ws))
  spec=importlib.util.spec_from_file_location('fixed_specialist_'+kind,script);mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)
  if hasattr(mod,'_configure_chinese_font'):mod._configure_chinese_font=lambda:None
  if kind=='battery_balance':
   mod.FONT_PATH=Path(sys.executable).parent.parent/'fonts/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'
  generator=mod.generate_battery_report if kind=='battery_balance' else mod.generate_report
  kwargs={}
  if kind=='battery_balance':
   def labeled_pdf(chart_path,output_path,display):
    display.labels['subtitle']={'synthetic':'模拟数据 · 非真实卫星状态','archive':'历史遥测 · 非实时状态','uploaded':'用户导入数据 · 单位与来源需核实'}[result['source']['kind']]
    return mod.build_pdf(chart_path,output_path,display)
   kwargs['pdf_builder']=labeled_pdf
  generated=generator(raw_json=payload,output_dir=temp/'reports',run_id=datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S'),template=template,**kwargs)
  bundle=Path(generated['markdown']).parent
  with zipfile.ZipFile(dest/'specialist-report.zip','w',compression=zipfile.ZIP_DEFLATED) as z:
   for p in bundle.rglob('*'):
    if p.is_file():z.write(p,str(p.relative_to(bundle)))
   z.write(payload,'input.json');z.write(template,'template.md')
  status.update(status='generated',generator=str(script.relative_to(ws.parent)),files=list(generated),note='原模板仅增加本次数据来源标识；专业正文和图表由原生成器运行产生。')
 (dest/'specialist-status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2))
