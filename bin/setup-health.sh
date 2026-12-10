#!/usr/bin/env bash
set -euo pipefail
fusion_repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
health_env="$fusion_repo/../health-runtime"
python3.12 -m venv "$health_env"
"$health_env/bin/python" -m pip install -r "$fusion_repo/integration/requirements-health.lock"
# Install fonts privately, never modify system packages.
if [[ ! -f "$health_env/fonts/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc" ]]; then
  font_tmp=$(mktemp -d)
  trap 'rm -rf -- "$font_tmp"' EXIT
  (cd "$font_tmp" && apt-get download fonts-wqy-zenhei)
  dpkg-deb -x "$font_tmp"/*.deb "$health_env/fonts"
fi

# Evidence-based PPTX export; separate from the web bundle.
npm ci --prefix "$fusion_repo/integration/presentation" --ignore-scripts
