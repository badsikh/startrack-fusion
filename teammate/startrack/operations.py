"""Business operations shared by planning, health, data and mission review."""
import asyncio,hashlib,io,json,time,zipfile
from datetime import datetime
from pathlib import Path
from uuid import UUID,uuid4
import httpx
from fastapi import Depends,HTTPException
from fastapi.responses import Response
from pydantic import BaseModel,Field,SecretStr,ConfigDict
from typing import Literal
class SnapshotImport(BaseModel):
 time_basis:Literal["Asia/Shanghai","UTC"]
from qwenpaw.constant import SECRET_DIR

class Connection(BaseModel):
 model_config=ConfigDict(extra='forbid')
 host:str=Field(pattern=r'^[A-Za-z0-9.\-]+$',max_length=253)
 port:int=Field(8123,ge=1,le=65535)
 secure:bool=False
 database:str=Field(pattern=r'^[A-Za-z_][A-Za-z0-9_]*$')
 table:str=Field('telemetry_raw_01',pattern=r'^[A-Za-z_][A-Za-z0-9_]*$')
 username:str=Field('default',min_length=1,max_length=128)
 password:SecretStr|None=None
class ImportWindow(BaseModel):
 satellite:str=Field(pattern=r'^SCS-01-0[12]$')
 start:datetime
 end:datetime

def register(router,owner):
 from .plugin import db,turns
 from .fusion import INTEGRATION,HEALTH_PYTHON
 with db() as c:c.execute('CREATE TABLE IF NOT EXISTS fusion_connections(owner TEXT PRIMARY KEY,value TEXT)')
 def connection(user):
  with db() as c:r=c.execute('SELECT value FROM fusion_connections WHERE owner=?',(user,)).fetchone()
  if not r:raise HTTPException(409,'请先填写并保存遥测数据库连接。')
  return json.loads(r[0])
 def public(d):return {**{k:v for k,v in d.items() if k!='password'},'hasPassword':bool(d.get('password'))}
 def endpoint(d):return ('https' if d['secure'] else 'http')+'://'+d['host']+':'+str(d['port'])+'/'
 async def query(d,sql,limit=64*1024*1024):
  # Credentials remain on this server; no redirects, proxies or write SQL.
  try:
   async with httpx.AsyncClient(timeout=httpx.Timeout(35,connect=6),follow_redirects=False,trust_env=False) as client:
    async with client.stream('POST',endpoint(d),params={'database':d['database'],'readonly':'2','max_execution_time':'30','max_result_rows':'500001','result_overflow_mode':'throw'},auth=(d['username'],d.get('password','')),content=sql.encode()) as r:
     if r.status_code!=200:raise HTTPException(422,f'数据库返回 HTTP {r.status_code}；请检查账号、库表和只读权限。')
     out=bytearray()
     async for block in r.aiter_bytes():
      out.extend(block)
      if len(out)>limit:raise HTTPException(413,'查询超过 64 MB，请缩短时段。')
     return bytes(out)
  except httpx.HTTPError:raise HTTPException(422,'无法连接遥测数据库；请检查服务器网络、地址与端口。')
 @router.get('/fusion/connections')
 async def get_connection(user=Depends(owner)):
  try:d=public(connection(user))
  except HTTPException:d=None
  return {'telemetry':d,'control':{'status':'unavailable','reason':'尚未提供可验证的真实控制协议和 ACK；当前仅本机仿真。'}}
 @router.put('/fusion/connections')
 async def save_connection(payload:Connection,user=Depends(owner)):
  try:old=connection(user)
  except HTTPException:old={}
  d=payload.model_dump(exclude={'password'})
  same=all(old.get(k)==d[k] for k in ('host','port','secure','database','username'))
  d['password']=payload.password.get_secret_value() if payload.password is not None else old.get('password','') if same else ''
  with db() as c:c.execute('INSERT OR REPLACE INTO fusion_connections VALUES(?,?)',(user,json.dumps(d)))
  return public(d)
 @router.post('/fusion/connections/test')
 async def test_connection(user=Depends(owner)):
  d=connection(user);out=await query(d,'SELECT 1 FORMAT TabSeparated',1024)
  if out.strip()!=b'1':raise HTTPException(422,'端点未返回预期的 ClickHouse 响应。')
  schema=await query(d,f'DESCRIBE TABLE `{d["database"]}`.`{d["table"]}` FORMAT JSON',65536)
  try:columns={r['name'] for r in json.loads(schema)['data']}
  except (ValueError,KeyError,TypeError):raise HTTPException(422,'无法读取数据库表结构。')
  missing=sorted({'id','param_code','value','onboard_time_utc'}-columns)
  return {'connected':True,'compatible':not missing,'missing':missing,'checkedAt':time.time(),'message':'连接与原包解码长表结构均通过。' if not missing else '连接成功，但缺少原包所需字段：'+','.join(missing)}
 @router.post('/fusion/connections/import')
 async def import_window(payload:ImportWindow,user=Depends(owner)):
  from zoneinfo import ZoneInfo
  def utc(v):return (v.replace(tzinfo=ZoneInfo('Asia/Shanghai')) if v.tzinfo is None else v).astimezone(ZoneInfo('UTC'))
  start,end=utc(payload.start),utc(payload.end)
  if not 0<(end-start).total_seconds()<=7*86400:raise HTTPException(422,'请选择大于零且不超过 7 天的查询时段。')
  d=connection(user)
  sql=f'''SELECT formatDateTime(onboard_time_utc, '%Y-%m-%d %H:%i:%S.%f', 'Asia/Shanghai') AS timestamp,param_code,value FROM `{d['database']}`.`{d['table']}` WHERE id='{payload.satellite}' AND onboard_time_utc>=toDateTime64('{start.strftime('%Y-%m-%d %H:%M:%S.%f')}',6,'UTC') AND onboard_time_utc<=toDateTime64('{end.strftime('%Y-%m-%d %H:%M:%S.%f')}',6,'UTC') ORDER BY onboard_time_utc LIMIT 500001 FORMAT CSVWithNames'''
  body=await query(d,sql);key=str(uuid4());dest=Path(SECRET_DIR)/'startrack/datasets'/key;dest.mkdir(parents=True,mode=0o700);path=dest/'telemetry.csv';path.write_bytes(body)
  try:
   proc=await asyncio.create_subprocess_exec(str(HEALTH_PYTHON),str(INTEGRATION/'inspect_telemetry.py'),str(path),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
   try:out,err=await asyncio.wait_for(proc.communicate(),40)
   finally:
    if proc.returncode is None:proc.kill();await proc.wait()
   if proc.returncode:raise HTTPException(422,'数据库结果未通过解码数值和时间校验。')
   info=json.loads(out)
   if info['rawRows']>=500001:raise HTTPException(413,'超过 50 万条，请缩短查询时段，不能使用截断数据。')
   info.update(id=key,name='数据库快照 · '+payload.satellite+' · '+payload.start.strftime('%m-%d %H:%M'),satellite=payload.satellite,uploaded=time.time(),origin={'kind':'clickhouse','database':d['database'],'table':d['table'],'requestedStart':start.isoformat(),'requestedEnd':end.isoformat(),'fetchedAt':time.time()})
   with db() as c:c.execute('INSERT INTO telemetry_datasets VALUES(?,?,?)',(key,user,json.dumps(info,ensure_ascii=False)))
   return info
  except BaseException:path.unlink(missing_ok=True);dest.rmdir();raise
 @router.get('/fusion/archive-snapshots')
 async def snapshots(user=Depends(owner)):
  from .fusion import WS
  files=list((WS/'gande/satellite_output/raw').glob('thermal_raw_*.json'))
  if not files:return []
  first=json.loads(files[0].read_text());rows=first['data']
  return [{'id':'thermal-july01','name':'原包补充热控历史 · 7 月 1 日','satellite':'SCS-01-01','rows':len(rows),'parameters':len(rows[0])-1,'start':rows[0]['timestamp'],'end':rows[-1]['timestamp'],'timezone':'原记录未标注时区，导入时必须选择解释方式','files':[p.name for p in files],'note':'两份 JSON 的数据内容相同，合并为一个数据集；原请求日期与实际数据日期不一致，以记录时间为准。'}]
 @router.post('/fusion/archive-snapshots/{name}/import')
 async def import_snapshot(name:str,payload:SnapshotImport,user=Depends(owner)):
  import csv
  from zoneinfo import ZoneInfo
  from .fusion import WS
  if name!='thermal-july01':raise HTTPException(404,'该历史快照不存在。')
  with db() as c:
   existing=c.execute("SELECT value FROM telemetry_datasets WHERE owner=? AND json_extract(value,'$.origin.snapshot')=? AND json_extract(value,'$.origin.timeBasis')=?",(user,name,payload.time_basis)).fetchone()
  if existing:return json.loads(existing[0])
  files=sorted((WS/'gande/satellite_output/raw').glob('thermal_raw_*.json'));sources=[json.loads(p.read_text()) for p in files]
  if not sources:raise HTTPException(404,'原包历史文件不存在。')
  hashes={hashlib.sha256(json.dumps(d['data'],sort_keys=True).encode()).hexdigest() for d in sources}
  if len(hashes)!=1:raise HTTPException(409,'原包记录已发生差异，不能继续按重复数据合并。')
  rows=sources[0]['data'];key=str(uuid4());dest=Path(SECRET_DIR)/'startrack/datasets'/key;dest.mkdir(parents=True,mode=0o700);path=dest/'telemetry.csv'
  try:
   with path.open('w',newline='') as stream:
    w=csv.DictWriter(stream,fieldnames=list(rows[0]));w.writeheader()
    for r in rows:
     value=datetime.fromisoformat(r['timestamp'])
     if value.tzinfo is None:value=value.replace(tzinfo=ZoneInfo(payload.time_basis))
     w.writerow({**r,'timestamp':value.astimezone(ZoneInfo('Asia/Shanghai')).isoformat()})
   proc=await asyncio.create_subprocess_exec(str(HEALTH_PYTHON),str(INTEGRATION/'inspect_telemetry.py'),str(path),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
   try:out,err=await asyncio.wait_for(proc.communicate(),40)
   finally:
    if proc.returncode is None:proc.kill();await proc.wait()
   if proc.returncode:raise HTTPException(422,'历史数据未通过输入校验。')
   info=json.loads(out);info.update(id=key,name='原包 7月1日热控 · 按'+payload.time_basis+'解释',satellite='SCS-01-01',uploaded=time.time(),origin={'kind':'backup-json','snapshot':name,'timeBasis':payload.time_basis,'timeBasisConfirmedByUser':True,'files':[{'name':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in files],'note':'记录无明确时区；依据用户选择转换到北京时间，不使用文件名的请求日期。'})
   with db() as c:c.execute('INSERT INTO telemetry_datasets VALUES(?,?,?)',(key,user,json.dumps(info,ensure_ascii=False)))
   return info
  except BaseException:path.unlink(missing_ok=True);dest.rmdir();raise
 @router.get('/turns/{key}/readiness')
 async def readiness(key:UUID,user=Depends(owner)):
  from .plugin import current
  from zoneinfo import ZoneInfo
  item=current(user,key)
  with db() as c:sid=c.execute('SELECT sid FROM turns WHERE owner=? AND id=?',(user,str(key))).fetchone()[0]
  history=turns(user,sid);result=item.get('result',{});rows=result.get('rows',[])
  if result.get('kind')=='command':
   from .fusion import state_for
   with db() as c:receipt=c.execute('SELECT value FROM sim_receipts WHERE owner=? AND turn=?',(user,str(key))).fetchone()
   version_ok=result['packet']['baseVersion']==state_for(user)['version']
   return {'mode':'simulation-only','checks':[{'name':'指令目标与参数','status':'computed','detail':'格式与参数范围已校验；请核对目标卫星与动作，仅作用于本机沙盘。'},{'name':'沙盘版本','status':'linked' if receipt or version_ok else 'missing','detail':'已有回执，查看归档结果。' if receipt else '草案对应当前沙盘版本。' if version_ok else '沙盘已更新，必须重新生成草案。'},{'name':'指令链路','status':'simulation','detail':'真实卫星链路未连接；下方返回本机仿真结果。'}]}

  selected=[rows[i] for i in result.get('selected',[]) if isinstance(i,int) and 0<=i<len(rows)]
  required=sorted({r['sat'] for r in selected if r.get('sat')});evidence=[];missing=[]
  def timestamp(value):
   t=datetime.fromisoformat(str(value));return (t if t.tzinfo else t.replace(tzinfo=ZoneInfo('Asia/Shanghai'))).timestamp()
  for sat in required:
   times=[r.get('sec') for r in selected if r.get('sat')==sat and isinstance(r.get('sec'),(int,float))];matches=[]
   for h in history:
    r=h.get('result',{});source=r.get('source',{})
    if h['status']!='done' or r.get('kind')!='health' or source.get('satellite')!=sat or source.get('kind')=='synthetic':continue
    try:covered=bool(times) and all(timestamp(source['start'])<=t<=timestamp(source['end']) for t in times)
    except (ValueError,KeyError,TypeError):covered=False
    if covered:matches.append({'turn':h['id'],'analysis':r.get('title'),'source':source.get('label'),'start':source.get('start'),'end':source.get('end'),'note':'只关联证据；分系统结果不能自动证明载荷可用。'})
   if matches:evidence.append({'satellite':sat,'reports':matches})
   else:missing.append(sat)
  return {'mode':'simulation-only','selectedTasks':len(selected),'satellites':required,'healthEvidence':evidence,'missingHealthSatellites':missing,'checks':[{'name':'轨道与排程','status':'computed' if selected else 'pending','detail':f'{len(selected)} 项入选任务；仅代表观测几何与排程约束。'},{'name':'同星同时间健康证据','status':'linked' if required and not missing else 'missing','detail':'尚无匹配证据：'+('、'.join(missing) or '当前草案未包含成像任务') if missing or not required else '已关联本任务中的匹配报告，仍需专业审核。'},{'name':'天气、载荷、机动和外部占用','status':'unverified','detail':'这些执行条件尚未联合核验，不可根据轨道窗口自动认定可执行。'},{'name':'指令链路','status':'simulation','detail':'当前仅本机仿真；真实执行需提供并验证控制协议与回执。'}]}
 @router.get('/conversations/{sid}/bundle')
 async def bundle(sid:UUID,user=Depends(owner)):
  history=turns(user,sid)
  if not history:raise HTTPException(404,'任务不存在。')
  if any(t['status']=='running' for t in history):raise HTTPException(409,'请等待任务完成或停止后再导出。')
  ids={t['id'] for t in history};data=io.BytesIO();manifest={}
  with zipfile.ZipFile(data,'w',zipfile.ZIP_DEFLATED) as z:
   def add(name,body):
    if isinstance(body,str):body=body.encode()
    z.writestr(name,body);manifest[name]=hashlib.sha256(body).hexdigest()
   safe=[{k:v for k,v in t.items() if k!='owner'} for t in history]
   for t in safe:
    if t.get('task'):t['task']={k:v for k,v in t['task'].items() if k!='dataset_path'}
   add('task-record.json',json.dumps(safe,ensure_ascii=False,indent=2))
   with db() as c:
    receipts=[]
    for table in ('submissions','sim_receipts'):
     receipts += [json.loads(v) for key,v in c.execute(f'SELECT turn,value FROM {table} WHERE owner=?',(user,)) if key in ids]
   add('receipts.json',json.dumps(receipts,ensure_ascii=False,indent=2))
   lines=['# 卫星任务归档','', '本包包含任务输入、工具结果、数据来源、报告和仿真回执。真实上注未接入。','']
   for t in safe:
    lines.extend(['## '+t['question'],'','状态：'+t['status'],'',t.get('result',{}).get('text',''), ''])
    for name in t.get('result',{}).get('report_files',[]):
     p=Path(SECRET_DIR)/'startrack/reports'/t['id']/name
     if p.is_file() and Path(name).name==name:add('reports/'+t['id']+'/'+name,p.read_bytes())
   add('README.md','\n'.join(lines));z.writestr('SHA256.json',json.dumps(manifest,indent=2))
  return Response(data.getvalue(),media_type='application/zip',headers={'Content-Disposition':f'attachment; filename="startrack-task-{sid}.zip"','Cache-Control':'no-store'})
