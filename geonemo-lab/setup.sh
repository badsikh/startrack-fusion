#!/usr/bin/env bash
# Linux x86_64 with Python 3.12, aria2c, tmux and curl. No daemon or sudo needed.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
mkdir -p cache vendor weights logs outputs
for tool in python3.12 aria2c tmux curl; do command -v "$tool" >/dev/null; done
if [[ ! -x .venv/bin/python ]]; then python3.12 -m venv .venv; fi
export PYTHONNOUSERSITE=1 PIP_CACHE_DIR="$PWD/cache/pip"
fetch_release() {
    local owner_repo="$1" commit="$2" target="$3"
    if [[ -d "vendor/$target" ]]; then
        if [[ ! -f "vendor/$target/.lab-revision" || "$(cat "vendor/$target/.lab-revision")" != "$commit" ]]; then
            echo "已有源码目录的版本未确认，请检查 vendor/$target" >&2
            return 1
        fi
        return 0
    fi
    curl --fail --location --retry 3 --proto '=https' \
        "https://codeload.github.com/$owner_repo/tar.gz/$commit" -o "cache/$target-$commit.tar.gz"
    .venv/bin/python - "$commit" "$target" <<'PY'
from pathlib import Path
import sys,tarfile,tempfile
commit, name = sys.argv[1:]
with tempfile.TemporaryDirectory(dir='vendor') as tmp, tarfile.open(f'cache/{name}-{commit}.tar.gz') as archive:
    if archive.pax_headers.get('comment') != commit:
        raise ValueError('Unexpected source revision')
    archive.extractall(tmp,filter='data')
    child, = Path(tmp).iterdir()
    (child/'.lab-revision').write_text(commit+'\n')
    child.rename(Path('vendor')/name)
PY
}
fetch_release NVIDIA/GeoNeMo d7d7f93cc6d8f9fb28ed6e3d832c229bd32e9d81 GeoNeMo
fetch_release Clay-foundation/model f14e698f3c237cabf8d28dec669a362d66625381 clay
.venv/bin/python -m pip install --timeout 120 --retries 5 -r requirements-a100.txt \
    ./vendor/GeoNeMo/contracts/client ./vendor/GeoNeMo/core/mcp
.venv/bin/python -m pip check
.venv/bin/python scripts/download_weights.py "$@"
.venv/bin/python data/sentinel2/prepare.py
./lab.sh embed
./lab.sh start
./lab.sh verify
