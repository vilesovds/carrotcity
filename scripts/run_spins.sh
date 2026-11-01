#!/bin/bash
cd /tmp
# keep-alive: невидимые тапы, чтобы экран не гас
( while true; do adb shell input tap 5 5 >/dev/null 2>&1; sleep 4; done ) &
KA=$!
trap "kill $KA 2>/dev/null" EXIT
python3 spin4.py "$1"
