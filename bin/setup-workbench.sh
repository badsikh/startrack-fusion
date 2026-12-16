#!/usr/bin/env bash
set -euo pipefail
umask 077
workbench_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$workbench_root"
python_bin=${PYTHON:-python3.12}
"$python_bin" -c 'import sys; assert sys.version_info[:2] == (3,12), "Please install Python 3.12"'
node -e 'if (+process.versions.node.split(".")[0]<18) throw Error("Node.js 18.20+ required")'
[[ -f .env ]] || { echo '先复制 .env.example 为 .env 并填写 DEEPSEEK_API_KEY。'; exit 1; }
"$python_bin" -m venv .venv
.venv/bin/python -m pip install -r requirements-workbench.txt -c requirements-workbench.constraints.txt
"$python_bin" -m venv .health-venv
.health-venv/bin/python -m pip install -r integration/requirements-health.lock
# Fonts are private dependencies, installed without sudo.
if [[ ! -f .health-venv/fonts/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc ]]; then
  font_tmp=$(mktemp -d)
  trap 'rm -rf -- "$font_tmp"' EXIT
  (cd "$font_tmp" && apt-get download fonts-wqy-zenhei fonts-dejavu-core)
  for font_deb in "$font_tmp"/*.deb; do dpkg-deb -x "$font_deb" "$workbench_root/.health-venv/fonts"; done
fi
npm ci --prefix source/console --ignore-scripts --no-audit --no-fund
(cd source/console && npx vite build --config vite.fusion.config.ts)
npm ci --prefix integration/presentation --ignore-scripts --no-audit --no-fund
.venv/bin/python bin/workbench.py setup
