#!/usr/bin/env bash
# Скачать модели OCR (rus+eng) в refs/tessdata — без sudo, из tessdata_fast.
# Нужно один раз после клонирования: python3 scripts/spin_lukoshko.py --status
# без моделей работает только по a11y.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p refs/tessdata/configs
printf 'tessedit_create_tsv 1\n' > refs/tessdata/configs/tsv
for lang in rus eng; do
    out="refs/tessdata/${lang}.traineddata"
    [ -s "$out" ] && { echo "уже есть: $out"; continue; }
    echo "качаю $lang…"
    curl -sSL -o "$out" "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/${lang}.traineddata"
done
tesseract --version >/dev/null 2>&1 || echo "ВНИМАНИЕ: tesseract не установлен (pacman -S tesseract)"
TESSDATA_PREFIX="$PWD/refs/tessdata" tesseract --list-langs 2>/dev/null | tail -n +2
