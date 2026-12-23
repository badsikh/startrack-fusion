#!/usr/bin/env bash
# One isolated GeoNeMo process, bound to the A100's loopback device only.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export PYTHONNOUSERSITE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
export HF_HOME="$PWD/cache/huggingface" TORCH_HOME="$PWD/cache/torch"
export HF_HUB_OFFLINE=1
python_bin="$PWD/.venv/bin/python"
session=startrack-geonemo-8201
mkdir -p logs outputs
is_ready() {
    "$python_bin" - <<'PY'
import json, sys
from urllib.request import urlopen
try:
    with urlopen("http://127.0.0.1:8201/readyz", timeout=2) as r:
        v = json.load(r)
    assert v.get("corpus")=="s2-clay" and v["dimension"]==1024 and v["status"]=="ready"
except Exception:
    sys.exit(1)
print("GeoNeMo Ready  |  http://127.0.0.1:8201/demo/  | ",v["chips"],"chips,",v["tool_count"],"tools")
PY
}
case "${1:-help}" in
    start)
        if tmux has-session -t "=$session" 2>/dev/null; then
            is_ready || { echo "会话已存在，请查看 logs/server.log"; exit 1; }
            exit 0
        fi
        "$python_bin" scripts/verify.py --files-only
        "$python_bin" - <<'PY'
import socket
with socket.socket() as s:
    s.bind(("127.0.0.1",8201))
PY
        tmux new-session -d -s "$session" -c "$PWD" 'exec ./lab.sh serve >>logs/server.log 2>&1'
        for i in {1..30}; do
            if is_ready; then exit 0; fi
            sleep 1
        done
        tail -n 14 logs/server.log
        exit 1 ;;
    serve)
        exec "$python_bin" scripts/server.py ;;
    status)
        is_ready ;;
    stop)
        if tmux has-session -t "=$session" 2>/dev/null; then
            tmux send-keys -t "=$session" C-c
        fi ;;
    ask)
        shift
        exec "$python_bin" scripts/ask.py "$@" ;;
    verify)
        exec "$python_bin" scripts/verify.py ;;
    embed)
        shift
        exec "$python_bin" scripts/embed.py "$@" ;;
    *)
        echo '用法  ./lab.sh {start|status|stop|ask|verify|embed|serve}'
        exit 2 ;;
esac
