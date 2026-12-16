#!/usr/bin/env bash
set -euo pipefail
umask 077
workbench_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$workbench_root"
[[ -x .venv/bin/python ]] || { echo '请先运行 ./bin/setup-workbench.sh'; exit 1; }
exec .venv/bin/python bin/workbench.py start
