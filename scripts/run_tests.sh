#!/usr/bin/env bash
# Все тесты логики (телефон не нужен).
set -u
cd "$(dirname "$0")/.."
PY=./.venv/bin/python
[ -x "$PY" ] || PY=python3
fail=0
for t in test_nav test_spin_logic test_visit_filter test_bonus; do
    printf '== %s\n' "$t"
    "$PY" "scripts/$t.py" || fail=1
done
exit $fail
