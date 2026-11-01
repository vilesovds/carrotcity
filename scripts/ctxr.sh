#!/usr/bin/env bash
# Компактный запуск любой команды: печатает только ХВОСТ вывода.
# Нужен, чтобы длинные логи/дампы никогда не попадали в контекст агента (413).
#
#   scripts/ctxr.sh 25 adb shell uiautomator dump /sdcard/ui.xml
#   scripts/ctxr.sh 40 python3 carrotcity.py status
set -uo pipefail

N="${1:-25}"
if [ "$N" = "-h" ] || [ "$N" = "--help" ] || [ "$#" -lt 2 ]; then
    echo "usage: scripts/ctxr.sh <lines-to-show> <command...>" >&2
    exit 2
fi
shift

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
"$@" >"$tmp" 2>&1
rc=$?
lines=$(wc -l <"$tmp")
bytes=$(wc -c <"$tmp")
echo "--- rc=$rc lines=$lines bytes=$bytes; last $N line(s) ---"
tail -n "$N" "$tmp"
exit "$rc"
