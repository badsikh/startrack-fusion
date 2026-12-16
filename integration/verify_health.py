"""Offline integration assertions against original algorithms and real adapters.
Run after restoring both backups: health-runtime/bin/python integration/verify_health.py
No external model call or real spacecraft command is made.
"""
import json,os,subprocess,tempfile,csv,time
from pathlib import Path
from datetime import datetime,timedelta
base=Path(__file__).resolve().parents[2];worker=Path(__file__).with_name('health_worker.py');env={**os.environ,'QWENPAW_WORKING_DIR':str(base/'guihua-server/state'),'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','PYTENSOR_FLAGS':'base_compiledir=/tmp/startrack-pytensor,openmp=False'}
checks=[]
def run(analysis,source='synthetic',**extra):
 p=subprocess.run([str(base/'health-runtime/bin/python'),str(worker)],input=json.dumps(dict(analysis=analysis,source=source,satellite='SCS-01-01',scenario='anomaly',**extra)),text=True,capture_output=True,timeout=160,env=env)
 if p.returncode:raise RuntimeError(p.stderr[-1200:])
 return json.loads(p.stdout)
a=run('thermal','archive')['result'];assert a['source']['samples']==5142 and len(a['metrics'])==259;assert a['health']['score'] is None;checks.append('historical CSV coverage and no unsupported health score')
a=run('energy_crisis')['result']['raw']['key_parameters']['能源危机记录'];assert a['能源危机次数']==1;event=a['能源危机数据'][0];assert event['持续秒数']==1490 and '11:48:20' in event['开始时间'];checks.append('actual original crisis detector finds injected interval')
assert run('battery_balance','archive').get('error');assert run('thermal','archive',start='2027-01-01',end='2027-01-02').get('error');checks.append('missing fields and out-of-range dates rejected')
with tempfile.TemporaryDirectory() as temp:
 path=Path(temp)/'telemetry.csv'
 with path.open('w') as f:
  w=csv.writer(f);w.writerow(['timestamp','TMD017','TMD018','TMD019'])
  for i in range(121):w.writerow([(datetime(2026,12,9,8)+timedelta(seconds=i*10)).isoformat(),3,5,28.2-i*.005])
 a=run('battery_balance','upload:verification',dataset_path=str(path),dataset_name='isolated regression fixture')['result'];assert a['source']['kind']=='uploaded';assert a['raw']['key_parameters']['平均净电流 (A)']==-2;checks.append('uploaded CSV changes actual energy result to -2 A')
a=run('system_status')['result'];b=run('system_status')['result'];assert b['source']['cache']['hit'];assert a['raw']==b['raw'];checks.append('Q01 exact-input cache reuses unchanged original result')
print(json.dumps({'passed':len(checks),'checks':checks},ensure_ascii=False,indent=2))
