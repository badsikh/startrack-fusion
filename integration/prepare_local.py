"""Generate private deployment manifests from locally supplied original packages."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]
ROLES = ('guihua', 'yingzheng', 'gande', 'gande_v2', 'taiyi', 'lisi')


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def category(path):
    parts = path.parts
    if '.git' in parts:
        return '原版本历史，完整保留用于追溯'
    if 'sessions' in parts or 'memory' in parts:
        return '历史对话与记忆，完整保留，不当作本次计算证据'
    if 'skill_pool' in parts:
        return 'QwenPaw 通用技能，完整保留；业务入口按权限调用'
    if path.name in ('SOUL.md', 'AGENTS.md', 'PROFILE.md', 'agent.json'):
        return '角色与运行定义，本地保留并适配服务器配置'
    if path.name in ('credentials.yaml', 'credentials.json', 'jobs.json', 'config.json'):
        return '外部服务与自动化配置，留档待按本服务器配置'
    if 'skills' in parts:
        return '专业技能、算法与模板，恢复至工作区供适配和调用'
    if 'raw' in parts or path.name.startswith('thermal_'):
        return '历史遥测，健康数据提供器与资料库'
    if 'output' in parts or 'report' in parts:
        return '历史诊断产物，资料库与回溯'
    return '原始支撑文件，完整保留用于数据、工具与迁移溯源'


def write_json(path, value):
    tmp = path.with_suffix('.json.tmp')
    try:
        with tmp.open('w') as stream:
            os.chmod(tmp, 0o600)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backups-dir', type=Path, default=REPO.parent / 'satellite-backups')
    parser.add_argument('--output-dir', type=Path, default=REPO / 'integration')
    parser.add_argument('--deepseek-base-url', help='The configured endpoint URL, without API keys.')
    parser.add_argument('--authorize-role-context', action='store_true', help='Confirm permission to send these role files to this DeepSeek endpoint; no request is sent by this script.')
    args = parser.parse_args()
    if bool(args.deepseek_base_url) != args.authorize_role_context:
        parser.error('首次生成角色授权清单须同时提供 --deepseek-base-url 和 --authorize-role-context。')
    if args.deepseek_base_url:
        url = urlsplit(args.deepseek_base_url)
        if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
            parser.error('接口地址必须是不含密钥、用户名、密码、查询参数的 HTTP(S) URL。')
    backups = args.backups_dir.resolve()
    for package in ('guihua', 'zhizi'):
        if not (backups / package / 'data').is_dir():
            parser.error(f'缺少原包目录：{backups / package / "data"}')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    consent = args.output_dir / 'professional-prompts.json'
    if not args.authorize_role_context and not consent.exists():
        parser.error('缺少本地角色授权清单。先核对原包和模型接口，再显式提供授权参数。')
    # Build all metadata before replacing any existing manifest.
    roles = None
    if args.authorize_role_context:
        files = []
        for role in ROLES:
            package = 'guihua' if role == 'guihua' else 'zhizi'
            for filename in ('SOUL.md', 'AGENTS.md', 'PROFILE.md'):
                relative = Path(package) / 'data/workspaces' / role / filename
                path = backups / relative
                if not path.resolve().is_relative_to(backups):
                    parser.error('角色文件不得链接到原包目录之外。')
                files.append({'role': role, 'file': filename, 'relative': str(relative), 'sha256': sha256(path), 'bytes': path.stat().st_size})
        roles = {'authorizedOn': datetime.now(timezone.utc).date().isoformat(),
                 'authorization': '部署者通过 --authorize-role-context 授权原角色资料用于此 DeepSeek 接口；本脚本不发送数据。',
                 'provider': 'deepseek', 'baseUrlSha256': hashlib.sha256(args.deepseek_base_url.rstrip('/').encode()).hexdigest(), 'files': files}
    inventory = []
    for package in ('guihua', 'zhizi'):
        for path in sorted((backups / package).rglob('*')):
            if path.is_file():
                if not path.resolve().is_relative_to(backups):
                    parser.error('原包文件不得链接到原包目录之外。')
                relative = path.relative_to(backups / package)
                inventory.append({'package': package, 'path': str(relative), 'bytes': path.stat().st_size, 'category': category(relative), 'sha256': sha256(path)})
    counts = Counter((row['package'], row['category']) for row in inventory)
    summary = [{'package': package, 'category': label, 'files': count} for (package, label), count in sorted(counts.items())]
    write_json(args.output_dir / 'backup-inventory.json', inventory)
    write_json(args.output_dir / 'backup-summary.json', summary)
    if roles:
        write_json(consent, roles)
    print(f'Generated local inventory: {len(inventory)} files; role consent {"created" if roles else "preserved"}. No external requests made.')


if __name__ == '__main__':
    main()
