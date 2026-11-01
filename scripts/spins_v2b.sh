#!/bin/bash
# v2: надёжное автокручение Лукошка
cd /tmp
MAX=${1:-10}
dump() { adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1; adb shell cat /sdcard/ui.xml > ui.xml 2>/dev/null; }
settled() { ! grep -q 'text="left-hand"' ui.xml; }   # элементы колеса = анимация
btn() { grep -oE 'text="ПОЙМАТЬ[^"]*"[^/]*bounds="\[[0-9]+,[0-9]+\]\[[0-9]+,[0-9]+\]"' ui.xml | head -1; }
balance() { grep -oE 'text="[0-9]{1,5}"[^/]*bounds="\[[0-9]+,[0-9]+\]\[[0-9]+,[0-9]+\]"' ui.xml | head -1 | grep -oE 'text="[0-9]+"' | grep -oE '[0-9]+'; }

for i in $(seq 1 $MAX); do
  dump
  # ждём остановки колеса
  for w in $(seq 1 10); do settled && break; sleep 2; dump; done
  B=$(btn)
  if [ -z "$B" ]; then echo "[$i] кнопки ПОЙМАТЬ нет — стоп"; break; fi
  BAL=$(balance)
  B2=$(echo "$B" | grep -oE '\[[0-9]+,[0-9]+\]\[[0-9]+,[0-9]+\]' | grep -oE '[0-9]+' | paste -sd' ')
  CX=$(( ( $(echo $B2|cut -d' ' -f1) + $(echo $B2|cut -d' ' -f3) ) / 2 ))
  CY=$(( ( $(echo $B2|cut -d' ' -f2) + $(echo $B2|cut -d' ' -f4) ) / 2 ))
  echo "[$i] $(echo "$B"|grep -oE 'text="[^"]*"')  btn=($CX,$CY)  баланс_до=$BAL"
  adb shell input tap $CX $CY
  sleep 8
  for w in $(seq 1 12); do dump; settled && break; sleep 2; done
  sleep 2
  adb exec-out screencap -p > "spin_$i.png"
  dump
  TITLE=$(grep -oE 'text="[^"]{4,70}"' ui.xml | sed 's/text="//;s/"$//' | grep -viE '^(Морковск|ЛУКОШКО С ПРИЗАМИ|ПОЙМАТЬ|ПОДРОБНЕЕ|Бесплатный|Скидка|Призы)$' | head -3 | paste -sd' | ')
  echo "     -> $TITLE"
done
echo "=== ФИНАЛ ==="; dump
grep -oE 'text="[^"]{1,70}"' ui.xml | sed 's/text="//;s/"$//' | grep -E '^[0-9]+$|ПОЙМАТЬ|СКИДКА|балл|БЕСПЛАТН|морков' | head -12
