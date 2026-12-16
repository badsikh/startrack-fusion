"""Read-only adapter of the backup's experience distiller; never inject prompts."""
import importlib.util,json,os,sys
from pathlib import Path
state=Path(os.environ['QWENPAW_WORKING_DIR']);ws=state/'workspaces';results=[]
for agent in ('gande','gande_v2'):
 script=ws/agent/'skills/experience-distiller/scripts/distiller.py'
 spec=importlib.util.spec_from_file_location('distiller_'+agent,script);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
 counts={name:0 for name in ('文件定位','参数修正','流程跳过','函数替换')};files=0;calls_total=0;failures=0
 for path in (ws/agent/'sessions').rglob('*.json'):
  if path.stat().st_size>20*1024*1024:continue
  try:calls=m.parse_session(str(path))
  except (ValueError,TypeError,KeyError,AttributeError):failures+=1;continue
  files+=1;calls_total+=len(calls)
  for name,fn in zip(counts,(m.match_file_location,m.match_parameter_correction,m.match_process_skip,m.match_function_replacement)):
   counts[name]+=len(fn(calls))
 results.append({'agent':agent,'sessions':files,'toolCalls':calls_total,'unreadable':failures,'patterns':counts})
print(json.dumps({'source':'原备份历史会话；不代表本次工作台对话','results':results,'note':'本地执行原始规则匹配；不向外部模型发送历史日志，不自动修改提示词。'},ensure_ascii=False))
