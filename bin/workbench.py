#!/usr/bin/env python3
"""Initialize and run the standalone workbench using only this checkout and .env."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]
RUNTIME = REPO / '.runtime'
DEPLOY = RUNTIME / 'guihua-server'
STATE = DEPLOY / 'state'
PRIVATE = DEPLOY / 'private'
INTEGRATION = RUNTIME / 'startrack-fusion/integration'
ROLES = {'guihua':'任务规划','yingzheng':'卫星自治','gande':'遥测数据','gande_v2':'遥测分析','taiyi':'健康诊断','lisi':'诊断报告'}


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    path.chmod(0o600)


def link(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        if path.resolve() == target.resolve():
            return
        path.unlink()
    elif path.exists():
        raise ValueError(f'拒绝覆盖现有目录：{path}')
    path.symlink_to(target)


def environment():
    from dotenv import dotenv_values
    values = {**dotenv_values(REPO / '.env'), **os.environ}
    key = values.get('DEEPSEEK_API_KEY', '').strip()
    if not key or key.lower().startswith(('your-', 'replace-', '填')):
        raise ValueError('请在 .env 中填写 DEEPSEEK_API_KEY。')
    url = (values.get('DEEPSEEK_BASE_URL') or 'https://api.deepseek.com/v1').rstrip('/')
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('DEEPSEEK_BASE_URL 必须是不含凭据的 HTTP(S) 接口地址。')
    os.environ.update({
        'QWENPAW_WORKING_DIR': str(STATE), 'QWENPAW_SECRET_DIR': str(PRIVATE),
        'QWENPAW_BACKUP_DIR': str(RUNTIME / 'backups'), 'QWENPAW_DISABLE_KEYRING': 'true',
        'QWENPAW_CONSOLE_STATIC_DIR': str(DEPLOY / 'startrack-public'),
        'QWENPAW_AUTH_ENABLED': 'true', 'STARTRACK_INSTALLATION_MODE': 'standalone',
        'STARTRACK_INTEGRATION_DIR': str(INTEGRATION),
        'STARTRACK_ROLE_CONTEXT_DIR': str(REPO / 'resources/roles'),
        'STARTRACK_HEALTH_PYTHON': str(REPO / '.health-venv/bin/python'),
        'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'PYTHONDONTWRITEBYTECODE': '1',
    })
    for name in ('AMAP_KEY', 'CAIYUN_TOKEN'):
        if values.get(name):
            os.environ[name] = values[name]
    return values, key, url


def initialize(values, key, url):
    for path in (STATE, PRIVATE, INTEGRATION):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    required = [REPO/'.health-venv/bin/python', REPO/'source/console/dist-fusion/fusion.html', REPO/'integration/presentation/node_modules/pptxgenjs']
    for path in required:
        if not path.exists():
            raise ValueError('缺少安装产物，请先运行 ./bin/setup-workbench.sh：' + str(path.relative_to(REPO)))
    # Copy application code only. No old server configuration or conversation is used.
    for source in (REPO/'integration').glob('*.py'):
        shutil.copy2(source, INTEGRATION/source.name)
    presentation = INTEGRATION/'presentation'
    presentation.mkdir(exist_ok=True)
    for source in (REPO/'integration/presentation').iterdir():
        if source.is_file():
            shutil.copy2(source, presentation/source.name)
    link(presentation/'node_modules', REPO/'integration/presentation/node_modules')
    shutil.copytree(REPO/'resources/reference', INTEGRATION/'reference', dirs_exist_ok=True)
    shutil.copytree(REPO/'resources/health/workspaces', STATE/'workspaces', dirs_exist_ok=True)
    shutil.copytree(REPO/'teammate/skills', STATE/'workspaces/guihua/skills', dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    shutil.copytree(REPO/'teammate/startrack', DEPLOY/'startrack', dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    from qwenpaw.config.config import Config, AgentProfileConfig, AgentProfileRef, ModelSlotConfig
    from qwenpaw.config.utils import save_config, load_config
    from qwenpaw.providers.provider_manager import ProviderManager
    config = load_config() if (STATE/'config.json').exists() else Config()
    model = values.get('DEEPSEEK_MODEL') or 'deepseek-chat'
    slot = ModelSlotConfig(provider_id='deepseek', model=model)
    # Preserve existing user-created agents on reconfiguration; hide the unused default.
    config.agents.profiles.pop('default', None)
    config.agents.active_agent = 'guihua'
    config.agents.agent_order = list(dict.fromkeys([*ROLES, *[r for r in config.agents.agent_order if r!='default']]))
    for role, title in ROLES.items():
        workspace = STATE/'workspaces'/role
        workspace.mkdir(parents=True, exist_ok=True)
        config.agents.profiles[role] = AgentProfileRef(id=role, workspace_dir=str(workspace), enabled=True)
        file = workspace/'agent.json'
        agent = AgentProfileConfig.model_validate_json(file.read_text()) if file.exists() else AgentProfileConfig(id=role,name=title,workspace_dir=str(workspace),system_prompt_files=['SERVER.md'],approval_level='STRICT')
        agent.active_model = slot
        agent.workspace_dir = str(workspace)
        write_json(file, agent.model_dump(exclude_none=True))
        (workspace/'SERVER.md').write_text('你是卫星地面工作台的'+title+'角色。使用本机受控工具的真实结果。明确历史、模拟和导入数据；缺参标未评价。不得声称真实卫星上注或未接通的服务已执行。\n')
        if not (workspace/'jobs.json').exists():
            write_json(workspace/'jobs.json', {'jobs':[]})
    config.user_timezone = 'Asia/Shanghai'
    config.security.allow_no_auth_hosts = []
    save_config(config)
    manager = ProviderManager.get_instance()
    if not manager.update_provider('deepseek', {'api_key':key, 'base_url':url}):
        raise ValueError('QwenPaw 未找到 DeepSeek 提供商，请检查安装版本。')
    manager.save_active_model(slot)
    login_file = RUNTIME/'login.json'
    if not login_file.exists():
        write_json(login_file, {'username':values.get('WORKBENCH_USERNAME') or 'admin','password':values.get('WORKBENCH_PASSWORD') or secrets.token_urlsafe(20)})
    login = json.loads(login_file.read_text())
    os.environ.update(QWENPAW_AUTH_USERNAME=login['username'], QWENPAW_AUTH_PASSWORD=login['password'])
    context_files = []
    for path in sorted((REPO/'resources/roles').glob('*/*.md')):
        context_files.append({'role':path.parent.name,'file':path.name,'relative':str(path.relative_to(REPO/'resources/roles')),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'bytes':path.stat().st_size})
    write_json(INTEGRATION/'professional-prompts.json', {'provider':'deepseek','origin':'项目内置角色说明；不是私有原包提示词','baseUrlSha256':hashlib.sha256(url.encode()).hexdigest(),'files':context_files})
    inventory=[]
    for base in [REPO/'resources', REPO/'teammate/skills']:
        for path in sorted(base.rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts:
                inventory.append({'package':'项目内置资源','path':str(path.relative_to(REPO)),'bytes':path.stat().st_size,'category':'离线算法与模板' if 'health' in path.parts else '项目角色说明' if 'roles' in path.parts else '轨道规划数据与工具','sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    write_json(INTEGRATION/'backup-inventory.json',inventory)
    counts=Counter((r['package'],r['category']) for r in inventory)
    write_json(INTEGRATION/'backup-summary.json',[{'package':a,'category':b,'files':n} for (a,b),n in counts.items()])
    write_json(INTEGRATION/'capabilities.json',json.loads((REPO/'resources/capabilities.json').read_text()))
    entries=[]
    for path in (INTEGRATION/'reference').glob('*.md'):
        relative='project_reference/'+path.name
        entries.append({'id':hashlib.sha256(relative.encode()).hexdigest()[:20],'path':str(path),'name':path.name,'relative':relative})
    (PRIVATE/'startrack').mkdir(exist_ok=True)
    subprocess.run([str(REPO/'.health-venv/bin/python'),str(INTEGRATION/'index_library.py'),str(PRIVATE/'startrack/library.sqlite')],input=json.dumps(entries).encode(),check=True)

    subprocess.run([sys.executable,str(DEPLOY/'startrack/install.py')],check=True)
    public=DEPLOY/'startrack-public'
    link(public/'fusion', REPO/'source/console/dist-fusion')
    link(public/'fusion.html', REPO/'source/console/dist-fusion/fusion.html')
    index=public/'index.html';index.write_text(index.read_text().replace('/plan.html','/fusion.html'))
    (public/'demo.html').write_text('<meta http-equiv="refresh" content="0;url=/fusion.html">')
    print('本机工作区已就绪。登录信息保存在 '+str(login_file),flush=True)


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['setup','start','doctor'])
    args=parser.parse_args()
    values,key,url=environment()
    if args.command=='doctor':
        paths=[STATE/'config.json',PRIVATE,INTEGRATION/'capabilities.json',REPO/'.health-venv/bin/python',REPO/'source/console/dist-fusion/fusion.html']
        missing=[str(p) for p in paths if not p.exists()]
        print(json.dumps({'ready':not missing,'missing':missing,'runtime':str(RUNTIME)},ensure_ascii=False))
        return 1 if missing else 0
    initialize(values,key,url)
    if args.command=='start':
        host=values.get('WORKBENCH_HOST') or '127.0.0.1'
        port=int(values.get('WORKBENCH_PORT') or '8088')
        if not 1<=port<=65535:raise ValueError('端口应在 1 至 65535 之间。')
        print(f'打开 http://{host}:{port}/fusion.html；Ctrl+C 停止。',flush=True)
        executable=str(Path(sys.executable).parent/'qwenpaw')
        os.execv(executable,[executable,'app','--host',host,'--port',str(port)])
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except (ValueError,FileNotFoundError) as exc:
        sys.exit(str(exc))
