#!/usr/bin/env python3
"""Check an already running local standalone installation; opt in to model calls."""
import argparse
import json
from pathlib import Path
import time
from uuid import uuid4
import requests
from dotenv import dotenv_values

repo=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--with-model',action='store_true',help='Send two small verification tasks to the configured DeepSeek API.')
args=parser.parse_args()
settings=dotenv_values(repo/'.env');port=int(settings.get('WORKBENCH_PORT') or '8088')
base=f'http://127.0.0.1:{port}/api/'
login=json.loads((repo/'.runtime/login.json').read_text());client=requests.Session()
r=client.post(base+'auth/login',json=login,timeout=15);r.raise_for_status()
client.headers.update(Authorization='Bearer '+r.json()['token'],**{'X-Agent-Id':'guihua'})
def get(path):
 r=client.get(base+'startrack/'+path,timeout=30);r.raise_for_status();return r.json()
catalog=get('fusion/catalog');assert len(catalog['roles'])==6 and len(catalog['analyses'])==14
assert catalog['defaultDataSource']=='synthetic'
search=get('fusion/search?q=蓄电池');assert search['hits']
coverage=get('coverage');assert coverage
inventory=get('fusion/inventory');assert inventory['files']
summary={'catalog':True,'search':True,'coverage':True,'inventory':True,'modelTasks':[]}
if args.with_model:
 sid=str(uuid4());parent=None
 for question,expected in [('请列出 SCS-01 星座成员，并说明哪些可以成像。','members'),('用含异常注入的模拟遥测，对 SCS-01-01 做蓄电池平衡分析，生成报告。','battery_balance')]:
  key=str(uuid4());r=client.post(base+'startrack/conversations/'+sid,json={'id':key,'parent':parent,'question':question,'agent':'auto','data_source':'synthetic','scenario':'anomaly'},timeout=30);r.raise_for_status()
  for _ in range(240):
   turn=get('turns/'+key)
   if turn['status']!='running':break
   time.sleep(1)
  assert turn['status']=='done',turn.get('error','task did not complete')
  result=turn['result'];assert expected in (result.get('analysis'),turn.get('task',{}).get('mode'))
  if expected=='battery_balance':
   for file in ['report.pdf','report.docx','telemetry.xlsx','briefing.pptx','specialist-report.zip']:
    assert file in result['report_files'],file
    download=client.get(base+'startrack/turns/'+key+'/reports/'+file,timeout=30);download.raise_for_status();assert len(download.content)>100
  summary['modelTasks'].append({'id':key,'kind':expected,'status':'done'});parent=key
 print('Live model routing, original algorithms and report downloads passed.')
(repo/'.runtime/smoke-result.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
print(json.dumps(summary,ensure_ascii=False))
