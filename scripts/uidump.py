#!/usr/bin/env python3
"""Компактный дамп a11y: XML остаётся на телефоне/в /tmp, в консоль — до 40 строк.

Зачем: полный `uiautomator dump` в контекст агента = десятки КБ и путь к
ошибке `413 Failed to buffer the request body`. Печатаем только сводку.

    python3 scripts/uidump.py                 # видимые узлы, min-h 30, max 40 строк
    python3 scripts/uidump.py --grep посет    # фильтр по text/content-desc
    python3 scripts/uidump.py --min-h 60 --max 20
    python3 scripts/uidump.py --xml /tmp/ui.xml   # разобрать готовый файл

Формат строки:  h=NN x=... y=...  "текст" [desc]
"""
import argparse
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

REMOTE = "/sdcard/ui.xml"


def adb(*args: str) -> str:
    return subprocess.run(
        ["adb", *args], capture_output=True, text=True, timeout=60
    ).stdout


def dump_xml(retries: int = 4) -> str:
    """Дамп с защитой от «молча старого дерева» (см. AGENTS.md 2.2)."""
    out = ""
    for _ in range(retries):
        adb("shell", "rm", "-f", REMOTE)
        out = adb("shell", "uiautomator", "dump", REMOTE)
        if "could not get idle" in out or "ERROR" in out:
            continue
        xml = adb("shell", "cat", REMOTE)
        if xml.lstrip().startswith("<?xml"):
            return xml
    return out


def parse_bounds(s: str):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", s or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return x1, y1, x2, y2


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--grep", default=None, help="фильтр по text/content-desc (регистронезависимо)")
    ap.add_argument("--min-h", type=int, default=30, help="минимальная высота узла, px")
    ap.add_argument("--max", type=int, default=40, help="максимум строк вывода")
    ap.add_argument("--xml", default=None, help="разобрать локальный файл вместо дампа")
    args = ap.parse_args()

    if args.xml:
        with open(args.xml, encoding="utf-8", errors="replace") as f:
            xml = f.read()
    else:
        xml = dump_xml()

    if not xml.lstrip().startswith("<?xml"):
        print("DUMP FAILED:", " ".join(xml.split())[:200], file=sys.stderr)
        return 1

    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        print("PARSE FAILED:", e, file=sys.stderr)
        return 1

    needle = args.grep.lower() if args.grep else None
    rows = []
    total = 0
    for node in root.iter("node"):
        total += 1
        text = (node.get("text") or "").strip()
        desc = (node.get("content-desc") or "").strip()
        if not text and not desc:
            continue
        b = parse_bounds(node.get("bounds", ""))
        if not b:
            continue
        x1, y1, x2, y2 = b
        h = y2 - y1
        if h < args.min_h:
            continue
        label = text or desc
        if needle and needle not in label.lower() and needle not in (text + " " + desc).lower():
            continue
        rows.append((y1, x1, h, (x1 + x2) // 2, (y1 + y2) // 2, text, desc))

    rows.sort()
    shown = rows[: args.max]
    print(f"nodes={total} matched={len(rows)} shown={len(shown)} (min-h={args.min_h})")
    clip = lambda s, n=48: s if len(s) <= n else s[: n - 1] + "…"
    for y1, x1, h, cx, cy, text, desc in shown:
        parts = []
        if text:
            parts.append(f'"{clip(text)}"')
        if desc:
            parts.append(f"[{clip(desc, 32)}]")
        print(f"h={h:4d} c=({cx:4d},{cy:4d})  {' '.join(parts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
