#!/usr/bin/env bash
# Все тесты логики (телефон не нужен).
set -u
cd "$(dirname "$0")/.."
# Берём venv, только если он рабочий (бывает, что .venv скопирован с другой
# машины и питон в нём не тот: тогда импорт Pillow падает — берём системный).
PY=./.venv/bin/python
if [ ! -x "$PY" ] || ! "$PY" -c "import PIL" >/dev/null 2>&1; then
    PY=python3
fi
fail=0
for t in test_nav test_spin_logic test_visit_filter test_bonus; do
    printf '== %s\n' "$t"
    "$PY" "scripts/$t.py" || fail=1
done
exit $fail
