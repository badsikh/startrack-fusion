#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."
root=$(pwd -P)
base=$(dirname "$root")/startrack
python=${STARTRACK_PYTHON:-"$root/.venv/bin/python"}
if [ ! -x "$python" ]; then python="$base/venv/bin/python"; fi
export PATH="$(dirname "$python"):$PATH"
export PYTHONPATH="$root/lib:$root/backend"
export PYTHONDONTWRITEBYTECODE=1
export QWENPAW_WORKING_DIR="$root/state"
export QWENPAW_CONSOLE_STATIC_DIR="$root/web"
export QWENPAW_SECRET_DIR="$root/private"
export QWENPAW_BACKUP_DIR="$root/backups"
export QWENPAW_DISABLE_KEYRING=true
export STARTRACK_TEAM_ROOT="${STARTRACK_TEAM_ROOT:-$root/teammate}"
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
mkdir -p "$root/run"
exec 9>"$root/run/server.lock"
flock -n 9 || exit 1
exec "$python" -m uvicorn fused_app:app --app-dir "$root/backend" --uds "$root/run/web.sock" --no-proxy-headers
