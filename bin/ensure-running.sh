#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."
root=$(pwd -P)
mkdir -p run
exec 8>run/launch.lock
flock -w 120 8
if ! tmux has-session -t '=startrack-fusion' 2>/dev/null; then
    tmux new-session -d -s startrack-fusion -c "$root" 'exec bin/start.sh >> run/service.log 2>&1' 8>&-
fi
for attempt in $(seq 1 100); do
    if curl --noproxy '*' --max-time 3 -fsS --unix-socket "$root/run/web.sock" http://localhost/api/fusion/planning/catalog >/dev/null 2>&1; then
        exit 0
    fi
    if ! tmux has-session -t '=startrack-fusion' 2>/dev/null; then
        echo "工作台启动中断，可在服务器的 $root/run/service.log 查看原因。" >&2
        exit 1
    fi
    sleep 1
done
echo "工作台仍在启动，可稍后重试。" >&2
exit 1
