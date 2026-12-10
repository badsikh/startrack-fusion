#!/usr/bin/env python3
"""Deploy the unified UI/plugin into an existing restored guihua server."""
from pathlib import Path
import argparse,shutil,subprocess,os
p=argparse.ArgumentParser();p.add_argument('--restart',action='store_true');a=p.parse_args()
repo=Path(__file__).resolve().parents[1];deploy=repo.parent/'guihua-server';state=deploy/'state';dist=repo/'source/console/dist-fusion';env={**os.environ,'QWENPAW_WORKING_DIR':str(state),'QWENPAW_SECRET_DIR':str(deploy/'private')}
for required in [state/'workspaces/guihua/agent.json',repo.parent/'satellite-backups/zhizi/data',repo.parent/'health-runtime/bin/python',dist/'fusion.html']:
 if not required.exists():raise SystemExit(f'缺少必要文件或目录：{required}')
subprocess.run([str(deploy/'venv/bin/python'),str(repo/'integration/restore_health.py')],env=env,check=True)
subprocess.run([str(deploy/'venv/bin/python'),str(repo/'integration/prepare_local.py')],env=env,check=True)
subprocess.run([str(deploy/'venv/bin/python'),str(repo/'integration/build_capabilities.py')],env=env,check=True)
for source in (repo/'teammate/startrack').rglob('*'):
 if source.is_file() and '__pycache__' not in source.parts:
  target=deploy/'startrack'/source.relative_to(repo/'teammate/startrack');target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
subprocess.run([str(deploy/'venv/bin/python'),str(deploy/'startrack/install.py')],env=env,check=True)
public=deploy/'startrack-public'
for name,target in [('fusion',dist),('fusion.html',dist/'fusion.html')]:
 path=public/name
 if path.is_symlink():path.unlink()
 elif path.exists():raise SystemExit(f'拒绝覆盖非软链接：{path}')
 path.symlink_to(target)
index=public/'index.html';index.write_text(index.read_text().replace('/plan.html','/fusion.html'))
(public/'demo.html').write_text('<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/fusion.html"><a href="/fusion.html">卫星地面工作台</a>')
if a.restart:
 subprocess.run(['systemctl','--user','restart','qwenpaw-guihua'],check=True)
 import time,urllib.request
 deadline=time.monotonic()+45
 while time.monotonic()<deadline:
  try:
   with urllib.request.urlopen('http://127.0.0.1:8088/api/auth/status',timeout=2) as response:
    if response.status==200:break
  except OSError:time.sleep(.5)
 else:raise SystemExit('服务已重启但 45 秒内未就绪，请检查 systemctl --user status qwenpaw-guihua。')
print('融合页面已安装：同源 /fusion.html；旧规划页 /plan.html；原管理台 /console。')
