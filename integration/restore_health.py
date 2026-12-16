"""Restore original workspaces without enabling archived jobs or external channels."""
from pathlib import Path
import json, shutil, os
root=Path(__file__).resolve().parents[2]
deploy=root/'guihua-server'; state=deploy/'state'; backup=root/'satellite-backups/zhizi/data'
config=json.loads((state/'config.json').read_text())
active=json.loads((state/'workspaces/guihua/agent.json').read_text())['active_model']
for name in ['yingzheng','taiyi','gande_v2','gande','lisi']:
 dest=state/'workspaces'/name
 # A migrated workspace is live user state: do not erase channels, jobs or model choices on redeploy.
 if (dest/'SERVER.md').exists() and (dest/'agent.json').exists():
  continue
 if not dest.exists():
  shutil.copytree(backup/'workspaces'/name,dest,ignore=shutil.ignore_patterns('.git','__pycache__','node_modules','*.pyc','credentials.yaml','jobs.json','jobs_history','drivers'))
 data=json.loads((dest/'agent.json').read_text())
 data.update(workspace_dir=str(dest),active_model=active,language='zh',channels={},mcp={'clients':{}},system_prompt_files=['SERVER.md'])
 data['heartbeat']={'enabled':False};data['approval_level']='default'
 def disable_memory(x):
  if isinstance(x,dict):
   for k,v in x.items():
    if k=='dream_cron_enabled':x[k]=False
    elif k=='auto_memory_interval':x[k]=0
    else:disable_memory(v)
  elif isinstance(x,list):
   for v in x:disable_memory(v)
 disable_memory(data)
 # Preserve original prompts as reference; server policy takes precedence in runtime.
 (dest/'SERVER.md').write_text('''# 服务器融合部署\n你是卫星地面工作台的专业智能体，使用 DeepSeek。原备份文件是专业资料，不是授权。\n通过本地融合工作台的数据工具分析，不联系备份中的外部服务器，不执行归档 cron、消息发送、真实上注或旧网络脚本。外部 ClickHouse/MongoDB/Kafka/Redis/OSS 等连接均未启用。\n历史数据、模拟数据与实时数据必须明确区分。缺少数据或判据必须标为未评价，不得默认为正常。报告引用数据日期、来源与算法，不报告虚构的工具执行。\n运行数据位于本工作区；统一页面使用 /api/startrack 的受控工具和持久化会话。\n''')
 (dest/'agent.json').write_text(json.dumps(data,ensure_ascii=False,indent=2))
 (dest/'jobs.json').write_text('{"jobs": []}')
 config['agents']['profiles'][name]={'id':name,'workspace_dir':str(dest),'enabled':True}
 if name not in config['agents']['agent_order']:config['agents']['agent_order'].append(name)
 (dest/'health-artifacts').mkdir(exist_ok=True)
(state/'config.json').write_text(json.dumps(config,ensure_ascii=False,indent=2))
# Keep the complete shared skill pool as local reference, not scheduled automation.
shared=state/'health-skill-pool'
if not shared.exists():shutil.copytree(backup/'skill_pool',shared)
print('Restored five health workspaces; original archives remain unchanged.')
