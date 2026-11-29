#!/bin/bash
# Автокручение "Лукошко с призами": тапаем кнопку ПОЙМАТЬ по её реальным bounds
cd /tmp
MAX=${1:-12}
for i in $(seq 1 $MAX); do
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  adb shell cat /sdcard/ui.xml > ui.xml 2>/dev/null

  BTN=$(grep -oE 'text="ПОЙМАТЬ[^"]*"[^/]*bounds="\[[0-9]+,[0-9]+\]\[[0-9]+,[0-9]+\]"' ui.xml | head -1)
  if [ -z "$BTN" ]; then
    echo "[$i] Кнопки ПОЙМАТЬ нет — попытки/морковки кончились или другой экран"
    grep -oE 'text="[^"]{1,60}"' ui.xml | grep -viE 'text=""' | head -15
    break
  fi
  LABEL=$(echo "$BTN" | grep -oE 'text="[^"]*"')
  B=$(echo "$BTN" | grep -oE 'bounds="\[[0-9]+,[0-9]+\]\[[0-9]+,[0-9]+\]"' | grep -oE '[0-9]+' | paste -sd' ')
  X1=$(echo $B | cut -d' ' -f1); Y1=$(echo $B | cut -d' ' -f2)
  X2=$(echo $B | cut -d' ' -f3); Y2=$(echo $B | cut -d' ' -f4)
  CX=$(( (X1+X2)/2 )); CY=$(( (Y1+Y2)/2 ))

  BAL=$(grep -oE 'text="[0-9]{1,5}"[^/]*bounds="\[[0-9]+,[0-9]+\]\[[0-9]+,[0-9]+\]"' ui.xml | awk -F'"' '{print $2" "$0}' | awk '$1+0>0' | head -1 | cut -d'"' -f2)
  echo "[$i] $LABEL  тап ($CX,$CY)  баланс=$BAL"
  adb shell input tap $CX $CY
  sleep 16
  adb exec-out screencap -p > "spin_$i.png"

  # что выпало
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  adb shell cat /sdcard/ui.xml > ui.xml 2>/dev/null
  PRIZE=$(grep -oE 'text="[^"]{3,70}"' ui.xml | sed 's/text="//;s/"$//' | grep -viE '^(Морковск|ЛУКОШКО С ПРИЗАМИ|ПОЙМАТЬ|ПОДРОБНЕЕ|Бесплатный|Скидка|Призы|✔)$' | head -6 | paste -sd' | ')
  echo "    выпало: $PRIZE"
done
echo "=== финал ==="
adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
adb shell cat /sdcard/ui.xml > ui.xml 2>/dev/null
grep -oE 'text="[^"]{1,70}"' ui.xml | sed 's/text="//;s/"$//' | grep -v '^$' | head -20
