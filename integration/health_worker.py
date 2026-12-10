"""Execute backup algorithms against an explicit local data provider in isolation.
Only data loading is adapted; original analysis functions remain unchanged.
"""
import contextlib, dataclasses, hashlib, importlib, json, os, sys, tempfile
from datetime import datetime,date
from pathlib import Path
import numpy as np
import pandas as pd
import yaml

STATE=Path(os.environ['QWENPAW_WORKING_DIR'])
WS=STATE/'workspaces'
GANDE=WS/'gande_v2'; TAIYI=WS/'taiyi'
sys.path[:0]=[str(TAIYI/'skills'),str(GANDE/'skills/telemetry_core'),str(GANDE)]
from report_methodologies.parameter_registry import load_parameter_definitions,ParameterDefinition
from report_methodologies.models import TelemetryMetric,NormalizedTelemetryData
from report_methodologies.quality_gate import evaluate_quality_gate
from report_methodologies.parameter_registry import get_critical_codes
from report_methodologies.evaluator import evaluate_metrics,calculate_health,EvaluationRule
CONFIG=GANDE/'configs/configs_q00_status_check.yaml'
CONFIG2=GANDE/'configs/configs_q00_status_check_02.yaml'
FUNCTIONS={
 'system_status':('system_status','get_system_status'),
 'battery_balance':('battery_balance','energy_balance_analysis'),
 'battery_aging':('battery_aging','battery_aging_assessment'),
 'solar_degradation':('solar_degradation','solar_array_degradation_assessment'),
 'anomaly_detection':('anomaly_detection','series_ave_sensor_outlier_detection'),
 'energy_crisis':('energy_crisis','energy_crisis_judge'),
 'power_safety':('power_safety','power_safety_mode_diagnosis'),
 'energy_predict':('energy_predict','energy_balance_predict'),
 'transponder_check':('transponder_check','transponder_check'),
}
TITLES={'thermal':'热控状态评估','measurement':'测传状态评估','router':'路由通信状态评估','spacecraft':'整星状态评估','telemetry':'遥测数据与趋势','system_status':'系统状态分析','battery_balance':'蓄电池平衡分析','battery_aging':'蓄电池工况与寿命评估','solar_degradation':'太阳阵衰降评估','anomaly_detection':'传感器异常检测','energy_crisis':'能源危机评估','power_safety':'能源安全模式诊断','energy_predict':'在轨能源平衡预测','transponder_check':'应答机检查'}

def clean(x):
 if dataclasses.is_dataclass(x):return clean(dataclasses.asdict(x))
 if isinstance(x,dict):return {str(k):clean(v) for k,v in x.items()}
 if isinstance(x,(list,tuple,set,np.ndarray)):return [clean(v) for v in x]
 if isinstance(x,(pd.DataFrame,)):return clean(x.to_dict('records'))
 if isinstance(x,pd.Series):return clean(x.tolist())
 if isinstance(x,(pd.Timestamp,datetime,date,Path)):return str(x)
 if isinstance(x,np.generic):return clean(x.item())
 if isinstance(x,float) and not np.isfinite(x):return None
 return x

def synthetic(config,definitions,scenario):
 # Reproducible pedagogical data, not reconstructed satellite telemetry.
 n=1081;t=np.arange(n);phase=t*2*np.pi/360
 columns={'timestamp':pd.date_range('2026-07-20 10:00:00',periods=n,freq='10s')}
 names={code:name for m in config['apid_info'].values() for name,code in m.items() if isinstance(code,str)}
 for code,name in names.items():
  d=definitions.get(code);r=d.rule if d else None
  if r and r.kind=='range':values=np.full(n,(r.minimum+r.maximum)/2)
  elif r and r.normal_values:values=np.full(n,float(next(iter(r.normal_values))))
  else:values=np.zeros(n)
  columns[code]=values
 overrides={'TMD019':29.1+.4*np.sin(phase),'TMD017':4+3*np.maximum(0,np.sin(phase)),'TMD018':np.full(n,4.7),'TMD009':6*np.maximum(0,np.sin(phase)), 'TMH025':np.where(np.sin(phase)<0,2.,0.),'TMD016':np.full(n,30.),'TMK7113':np.ones(n),'TMK7114':np.zeros(n),'TMK7115':np.zeros(n),'TMK4323':np.zeros(n),'TMU218':20+3*np.sin(phase),'TMU219':20+3*np.sin(phase),'TMU017':np.full(n,85.),'TMU508':np.full(n,85.),'TMN017-b7':np.ones(n),'TMN006':np.full(n,.2),'TMN004':np.full(n,12.),'TMC001':t.astype(float),'TMC020':np.full(n,.4),'TMC021':np.full(n,5.)}
 for i in range(10,16):overrides[f'TMD{i:03}']=2+.05*np.sin(phase+i)
 for i in range(3,9):overrides[f'TMD{i:03}']=29+.2*np.sin(phase+i)
 for code,name in names.items():
  if '温度' in name:overrides[code]=20+3*np.sin(phase+len(code))
 # A 92-minute orbit with a 35-minute eclipse supplies stable sunlit samples
 # for the original solar-array normalization method, without changing its rules.
 overrides['TMD009']=np.where((t/6)%92<35,0.,20.-t/1080)
 overrides['TMH025']=np.where((t/6)%92<35,2.,0.)
 overrides['TMU218']=70.+np.sin(phase);overrides['TMU219']=70.+np.sin(phase)
 columns.update(overrides)
 if scenario=='anomaly':
  for code,name in names.items():
   if '温度' in name and code in definitions:
    r=definitions[code].rule
    if r.maximum is not None:columns[code]=np.array(columns[code],copy=True);columns[code][500:620]=r.maximum+5;break
  columns['TMD015'][400:800]=.1;columns['TMD019'][650:800]=26.0
  columns['TMU508'][650:800]=170;columns['TMN004'][650:800]=10.5;columns['TMN006'][650:800]=1.5
  columns['TMU017'][650:800]=170
 return pd.DataFrame(columns),names,{'kind':'synthetic','label':'可复现模拟遥测 · '+('含异常注入' if scenario=='anomaly' else '基准场景'),'generator':'startrack-synthetic-v1','scenario':scenario,'cadenceSeconds':10,'injected':(['单通道温度越限','太阳阵 F 电流降低','电池电压降低','能源危机标志'] if scenario=='anomaly' else []),'warning':'参数为教学模拟，不代表任何真实卫星状态；采用原包型号配置演示算法。'}

def historical():
 path=next((WS/'gande/satellite_output/raw').glob('thermal_telemetry_*.csv'),None)
 if path is None:raise ValueError('当前安装没有私有历史遥测，请选择明确模拟数据，或导入 CSV / Excel 后分析。')
 raw=pd.read_csv(path,dtype={'raw_value':str,'value_str':str})
 # Only decoded numeric values are assessed; raw hex is never assumed physical.
 raw['decoded']=pd.to_numeric(raw['value'],errors='coerce')
 known={'开':1,'关':0,'准':255,'禁':0}
 raw['decoded']=raw['decoded'].fillna(raw['value_str'].map(known))
 raw['timestamp']=pd.to_datetime(raw['onboard_time_bj'],utc=True).dt.tz_convert('Asia/Shanghai').dt.tz_localize(None)
 frame=raw.pivot_table(index='timestamp',columns='param_code',values='decoded',aggfunc='last').reset_index()
 names=raw.drop_duplicates('param_code').set_index('param_code')['param_name'].to_dict()
 return frame,names,{'kind':'archive','label':'zhizi 原备份历史热控遥测','file':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'satellite':'SCS-01-01','rawRows':len(raw),'parameters':len(names),'undecodedRows':int(raw['decoded'].isna().sum()),'decodedRows':int(raw['decoded'].notna().sum()),'warning':'历史备份，非实时链路。状态文本按开=1、关=0、准=255、禁=0编码供展示；已解码不代表具备健康判据。未提供采样节奏，不能仅凭间隔认定丢帧。'}

def run(q):
 if q.get('satellite','SCS-01-01') not in ('SCS-01-01','SCS-01-02'):raise ValueError('健康分析目前只适配原包 SCS-01-01/02 的型号判据，不能套用到其他卫星。')
 cfgpath=CONFIG2 if q.get('satellite')=='SCS-01-02' else CONFIG
 config=yaml.safe_load(cfgpath.read_text());defs=load_parameter_definitions(cfgpath)
 if q.get('satellite')=='SCS-01-02':
  # Taiyi's fixed thermal/energy registry is explicitly for 01; never reuse it on 02.
  names_to_codes={name:code for m in config['apid_info'].values() for name,code in m.items()}
  defs={}
  for name,r in config['kwargs'].get('thresholds',{}).items():
   code=names_to_codes.get(name)
   if code and isinstance(r,dict) and isinstance(r.get('min'),(float,int)) and isinstance(r.get('max'),(float,int)):
    defs[code]=ParameterDefinition(code=code,category='02星配置判据',rule=EvaluationRule(kind='range',minimum=r['min'],maximum=r['max'],source=cfgpath.name+':kwargs.thresholds'))
 if q['source']=='archive':
  if q.get('satellite','SCS-01-01')!='SCS-01-01':raise ValueError('历史热控数据仅有 SCS-01-01，请切换该星或明确选择模拟数据。')
  df,names,source=historical()
 elif q['source'].startswith('upload:'):
  from telemetry_input import load_csv
  df,names,source=load_csv(q['dataset_path'])
  source['label']=q.get('dataset_name','用户导入遥测')
  if q.get('dataset_origin'):source['origin']=q['dataset_origin']
 else:df,names,source=synthetic(config,defs,q.get('scenario','anomaly'))
 names={**{code:name for m in config['apid_info'].values() for name,code in m.items() if isinstance(code,str)},**names}
 begin,end=df.timestamp.min(),df.timestamp.max()
 source['available']=[str(begin),str(end)]
 start=pd.Timestamp(q.get('start') or begin);finish=pd.Timestamp(q.get('end') or end)
 if start.tzinfo:start=start.tz_convert('Asia/Shanghai').tz_localize(None)
 if finish.tzinfo:finish=finish.tz_convert('Asia/Shanghai').tz_localize(None)
 if start>finish:raise ValueError('开始时间不得晚于结束时间。')
 if start<begin or finish>end:raise ValueError(f'所选数据仅覆盖北京时间 {begin} 至 {end}，不能替换成今天或外推。')
 df=df[(df.timestamp>=start)&(df.timestamp<=finish)].reset_index(drop=True)
 if df.empty:raise ValueError('所选时段没有遥测数据。')
 steps=df.timestamp.sort_values().diff().dt.total_seconds().dropna()
 source['observedIntervals']={'medianSeconds':float(steps.median()) if len(steps) else None,'maximumSeconds':float(steps.max()) if len(steps) else None,'note':'观测时间间隔不等于已证实丢帧；未提供预期采样节奏。'}
 source.update(start=str(df.timestamp.min()),end=str(df.timestamp.max()),samples=len(df),satellite=q.get('satellite','SCS-01-01'))
 source['frameSha256']=hashlib.sha256(df.to_csv(index=False).encode()).hexdigest()
 kind=q['analysis'];scope={'thermal':('温度','热控','加热'),'measurement':('测控','测传','应答','指令','上注'),'router':('路由','通信','端口','网络'),'battery_balance':('电池','母线','负载'),'battery_aging':('电池','电压','电流'),'solar_degradation':('太阳','阳照'),'anomaly_detection':('太阳',),'energy_crisis':('能源','电池'),'power_safety':('能源','电池','模式'),'energy_predict':('电池','电流','电压'),'transponder_check':('应答','测控')}.get(kind,())
 codes=[c for c in df.columns if c!='timestamp' and (not scope or any(s in names.get(c,c) for s in scope))]
 metrics=[]
 critical=get_critical_codes({'thermal':'热控','measurement':'测传','router':'路由'}.get(kind,kind)) if kind in ('thermal','measurement','router') else set()
 for c in codes:
  vals=pd.to_numeric(df[c],errors='coerce').dropna()
  if vals.empty:continue
  counts={format(float(v),'.12g'):int(n) for v,n in vals.value_counts().items()}
  metrics.append(TelemetryMetric(name=names.get(c,c),code=c,category=kind,value_counts=counts,min_value=float(vals.min()),max_value=float(vals.max()),samples=[{'timestamp':str(t),'value':float(v)} for t,v in zip(df.timestamp,df[c]) if pd.notna(v)] if c in critical else []))
 assessments=evaluate_metrics(metrics,{c:d.rule for c,d in defs.items()});health=calculate_health(assessments)
 summaries=[{'code':a.metric.code,'name':a.metric.name,'min':a.metric.min_value,'max':a.metric.max_value,'status':a.status,'samples':a.sample_count,'abnormal':a.abnormal_count,'normalRatio':a.normal_ratio,'rule':a.rule_source,'message':a.message} for a in assessments]
 summaries.sort(key=lambda m:(-m['abnormal'],m['status']=='未评价',m['code']))
 charts=[]
 for m in summaries[:12]:
  values=df[['timestamp',m['code']]].dropna();stride=max(1,len(values)//240)
  points=values.iloc[::stride]
  charts.append({'code':m['code'],'name':m['name'],'times':[str(t) for t in points.timestamp],'values':clean(points[m['code']].tolist()),'min':m['min'],'max':m['max']})
 quality=evaluate_quality_gate(NormalizedTelemetryData(profile='server-decoded-csv',scope={'thermal':'热控','measurement':'测传','router':'路由'}.get(kind,kind),source_path=source.get('label',''),data_range={'start_time':source['start'],'end_time':source['end']},metrics=metrics,metadata={'request_time':{'start_time':str(start),'end_time':str(finish)}})) if kind in ('thermal','measurement','router') else None
 if not quality or not quality['passed']:
  health['evaluatedIndicators']={k:health.get(k) for k in ('score','risk_level','coverage_ratio','confidence')}
  health['indicatorScore']=health.get('score');health['score']=None
  health['risk_level']='整体未评价' if metrics else '数据不足'
  health['formalAssessment']='未通过适用的完整证据门禁；局部指标统计不构成整星或分系统健康评分'
 raw=None;algorithm='taiyi/report_methodologies/evaluator.evaluate_metrics';limitation=['原包部分判据为参数量程；覆盖率与分数仅描述已评价字段，不代表整星健康或任务可执行性。']
 if kind in FUNCTIONS:
  # Adapt only the data access boundary to the selected local frame.
  legacy=kind in ('battery_aging','solar_degradation')
  legacy_root=WS/'gande/satellite_autonomy_ground/satellite_autonomy/scripts'
  if legacy:sys.path.insert(0,str(legacy_root))
  import utils.read_utils as reader
  def get_df(*args,**kwargs):
   focus=args[3] if len(args)>3 else kwargs.get('focus_parameters')
   if focus:
    absent=[c for c in focus if c not in df.columns]
    if absent:raise ValueError('所选数据缺少参数：'+','.join(absent[:30]))
    selected=df[['timestamp',*dict.fromkeys(focus)]].copy()
   else:selected=df.copy()
   selected['timestamp']=selected.timestamp.dt.tz_localize('Asia/Shanghai')
   return selected
  reader.get_df_data=get_df
  reader.find_closest_csv=lambda *args,**kwargs: (['local-provider'],0)
  reader.read_multiple_csv=lambda *args,**kwargs: df.copy()
  module,func=FUNCTIONS[kind];mod=importlib.import_module('utils.power_utils_csv' if legacy else f'skills.{module}.{module}')
  params=config['kwargs']
  knowledge=WS/'gande/satellite_autonomy_ground/satellite_autonomy/scripts/knowledge'
  def rep(x):
   if isinstance(x,dict):return {k:rep(v) for k,v in x.items()}
   if isinstance(x,list):return [rep(v) for v in x]
   if isinstance(x,str) and '${ROOT_DIR}' in x:return str(knowledge/Path(x).name)
   return x
  params=rep(params)
  if kind=='system_status':params['module_info']=config.get('module_info',{})
  if legacy:params.update(params.get('Q11' if kind=='battery_aging' else 'Q12',{}))
  with tempfile.TemporaryDirectory(prefix='startrack-health-') as temporary:
   if kind=='solar_degradation':
    staged=df.copy();staged['timestamp']=staged.timestamp.dt.tz_localize('Asia/Shanghai').dt.tz_convert('UTC')
    path=Path(temporary)/'telemetry.csv';staged.to_csv(path,index=False)
    mod.find_closest_csv=lambda *a,**kw:([str(path)],0)
   raw=None
   if kind=='system_status':
    import cache.schema as cache_schema
    from cache.writer import extract_and_save
    identity=hashlib.sha256((source['frameSha256']+q.get('satellite','SCS-01-01')+cfgpath.read_text()+Path(mod.__file__).read_text()+Path(__file__).read_text()).encode()).hexdigest()
    cache_dir=STATE/'health-cache'/identity;cache_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
    cache_schema.DB_PATH=cache_dir/'snapshot.sqlite'
    if cache_schema.DB_PATH.exists():
     with cache_schema.get_db(readonly=True) as cache_db:
      row=cache_db.execute('SELECT raw_result_json FROM daily_snapshot WHERE task_id=? AND satellite=?',('Q01',q.get('satellite','SCS-01-01'))).fetchone()
      if row:raw=json.loads(row[0])['raw_result']
    source['cache']={'hit':raw is not None,'key':identity,'adapter':'gande_v2/cache; isolated by exact input, configuration and code hash'}
   if raw is None:
    raw=clean(getattr(mod,func)(log_dir='',input_time={'start_time':start.isoformat(),'end_time':finish.isoformat()},apid_info=config['apid_info'],**params))
    if kind=='system_status':
     extract_and_save({'meta':{'task_id':'Q01','satellite':q.get('satellite','SCS-01-01'),'input_time':{'start_time':str(start),'end_time':str(finish)}},'raw_result':raw})
  algorithm=(f'gande/satellite_autonomy_ground/satellite_autonomy/scripts/utils/power_utils_csv.py:{func}' if legacy else f'gande_v2/skills/{module}/{module}.py:{func}')
  if kind=='battery_aging' and '总体统计' in raw.get('key_parameters',{}):
   statistics=raw['key_parameters']['总体统计'];details=raw.get('full_data',{}).get('工况分析结果',{})
   statistics.setdefault('候选工况总数',statistics.get('工况总数',0))
   statistics['有效工况总数']=len(details.get('id',[]));statistics['工况总数']=statistics['有效工况总数']
   limitation.append('候选与有效工况分别计数；原算法工况时间按 UTC 返回，展示与报告转换为北京时间。')
  if kind=='transponder_check' and len(df)>1 and df.timestamp.diff().dt.total_seconds().max()>3:limitation.append('原应答机算法按不大于 3 秒连续帧判断停滞；当前采样较疏，不能据无故障记录认定正常。')
  if kind=='battery_aging':limitation.append('寿命评估仅针对识别出的工况；模拟数据不能验证真实寿命。')
  if kind=='energy_predict' and raw.get('full_data',{}).get('soc_values'):
   prediction=raw['full_data'];vals=[float(v)*100 for v in prediction['soc_values']]
   charts.insert(0,{'code':'SoC-prediction','name':'任务期间 SoC 预测（%）','times':[str(v)+' 分钟' for v in prediction['times']],'values':vals,'min':min(vals),'max':max(vals)})
  if kind=='energy_predict':limitation.append('能源预测使用原配置的任务功耗与轨道假设，不代表已经核验的实际任务负载。')
 if not metrics:limitation.append('所选数据没有该分系统可评价的数值样本。')
 return clean({'kind':'health','title':TITLES[kind],'analysis':kind,'source':source,'algorithm':algorithm,'config':cfgpath.name,'configSha256':hashlib.sha256(cfgpath.read_bytes()).hexdigest(),'health':health,'qualityGate':quality,'metrics':summaries,'charts':charts,'raw':raw,'limitations':limitation,'dataColumns':len(df.columns)-1})

if __name__=='__main__':
 q=json.load(sys.stdin)
 try:
  with contextlib.redirect_stdout(sys.stderr):result=run(q)
  print(json.dumps({'result':result},ensure_ascii=False,allow_nan=False))
 except Exception as e:
  import traceback;traceback.print_exc(file=sys.stderr)
  print(json.dumps({'error':str(e)},ensure_ascii=False))
