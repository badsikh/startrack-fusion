"""Verify all bundled health analyses without private packages or an external model."""
import json
import os
from pathlib import Path
import subprocess

repo=Path(__file__).resolve().parents[1]
python=repo/'.health-venv/bin/python'
state=repo/'.runtime/guihua-server/state'
env={**os.environ,'QWENPAW_WORKING_DIR':str(state),'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','PYTENSOR_FLAGS':f'base_compiledir={repo}/.runtime/pytensor,openmp=False'}
kinds=['thermal','measurement','router','spacecraft','telemetry','system_status','battery_balance','battery_aging','solar_degradation','anomaly_detection','energy_crisis','power_safety','energy_predict','transponder_check']
checks=[]
for kind in kinds:
 task={'analysis':kind,'source':'synthetic','satellite':'SCS-01-01','scenario':'anomaly'}
 p=subprocess.run([str(python),str(repo/'integration/health_worker.py')],input=json.dumps(task),text=True,capture_output=True,env=env,timeout=180,check=True)
 value=json.loads(p.stdout)
 if 'result' not in value:raise RuntimeError(f'{kind}: {value.get("error","missing result")}')
 result=value['result']
 assert result['source']['kind']=='synthetic'
 if kind=='energy_crisis':assert result['raw']['key_parameters']['能源危机记录']['能源危机次数']==1
 checks.append({'analysis':kind,'passed':True});print(kind+': passed',flush=True)
(repo/'.runtime/health-verification.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2))
print('All 14 bundled analyses passed; no private telemetry or external model used.')
