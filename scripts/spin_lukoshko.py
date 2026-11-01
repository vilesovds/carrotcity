#!/usr/bin/env python3
"""Крутить «Лукошко с призами»: кнопка ищется по тексту (OCR), а не по координатам.

Почему так: кнопки и плитки не всегда на одних и тех же местах, а `uiautomator`
на игровых экранах часто отдаёт пустое дерево. Поэтому надпись кнопки читаем
с картинки (tesseract + локальные rus/eng модели, см. carrotcity_ocr.py),
и жмём ТОЛЬКО то, что начинается с «ПОЙМАТЬ»:

    ПОЙМАТЬ ПРИЗ            → бесплатный спин (цена 0)
    ПОЙМАТЬ ЗА 7            → платный, цена из текста (7)
    ПОЙМАТЬ ЕЩЁ ЗА 7        → платный, цена из текста (7)

Ничего похожего не нашли — не жмём вообще (на главном экране игры есть
жёлтая «КУПИТЬ БИЛЕТ ЗА 55 🥕», её трогать нельзя).

Запуск:
    python3 scripts/spin_lukoshko.py --status                 # что на экране
    python3 scripts/spin_lukoshko.py                          # план (dry-run)
    python3 scripts/spin_lukoshko.py --yes                    # крутить (по --max)
    python3 scripts/spin_lukoshko.py --yes --free-only        # только бесплатный
    python3 scripts/spin_lukoshko.py --yes --max 3 --budget 21
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import carrotcity_ocr as ocr  # noqa: E402
from carrotcity import CarrotCity, load_state, save_state, screenshot, today  # noqa: E402

SPIN_LABEL = re.compile(r"^[^а-яёa-z]*по[йи]мат", re.I)   # надпись кнопки с начала строки
COST_RE = re.compile(r"(?:за|[з3][аa])\s*([0-9]{1,3})", re.I)   # «за 7», OCR: «3A 7»
FREE_RE = re.compile(r"приз", re.I)                # «ПОЙМАТЬ ПРИЗ» = бесплатно
SPIN_TIMEOUT = 60.0
POLL = 1.5
# варианты предобработки кнопки: (upscale, threshold)
BAND_VARIANTS = ((3, 150), (2, None))

CHROME = (
    "морковск", "подробнее о призе", "поймать", "поделиться", "закрыть",
    "условия", "скидка действует", "морковки", "home", "перейти вверх",
    "лукошко", "задания", "правила", "бесплатный приз",
)


def yellow_bands(img, y_from: float = 0.25, min_cover: float = 0.45, min_h: int = 25):
    """Горизонтальные жёлтые полосы: [(центр_y, высота), ...] — кандидаты в кнопки."""
    import numpy as np

    a = np.asarray(img.convert("RGB"), dtype="int16")
    h = a.shape[0]
    m = (a[:, :, 0] > 195) & (a[:, :, 1] > 140) & (a[:, :, 1] < 215) & (a[:, :, 2] < 95)
    ys = np.where(m.mean(axis=1) > min_cover)[0]
    ys = ys[ys > h * y_from]
    if len(ys) == 0:
        return []
    bands, start, prev = [], ys[0], ys[0]
    for y in ys[1:]:
        if y - prev > 6:
            bands.append((start, prev))
            start = y
        prev = y
    bands.append((start, prev))
    return [(int((s + e) // 2), int(e - s + 1)) for s, e in bands if e - s + 1 >= min_h]


def parse_label(text: str) -> int | None:
    """Цена из надписи кнопки: «ПОЙМАТЬ ПРИЗ» → 0, «ПОЙМАТЬ ЗА 7» → 7, иначе None.

    Терпит мусор от OCR: «| ПОЙМАТЬ 3A 7} ;» тоже даёт 7.
    """
    low = text.lower().strip()
    if len(low) > 40 or "через" in low or "можно" in low:
        return None                      # подпись таймера, а не кнопка
    if not SPIN_LABEL.match(low):
        return None
    m = COST_RE.search(low)
    if m:
        return int(m.group(1))
    return 0 if FREE_RE.search(low) else None


def read_button(img) -> dict | None:
    """Найти кнопку спинов по тексту. Возвращает {text, cost, x, y, src}."""
    w, h = img.size
    # 1) жёлтые полосы — режем по ним и читаем надпись построчно (psm 7)
    for cy, bh in yellow_bands(img, min_h=60):
        top, bottom = max(0, cy - bh // 2 - 12), min(h, cy + bh // 2 + 12)
        crop = img.crop((0, top, w, bottom))
        for up, th in BAND_VARIANTS:
            for line in ocr.ocr_lines(crop, psm=7, upscale=up, threshold=th):
                cost = parse_label(line.text)
                if cost is not None:
                    return {"text": line.text.strip(), "cost": cost,
                            "x": min(max(line.cx, 40), w - 40),
                            "y": top + line.cy, "src": "ocr-band"}
    # 2) если полосы не дали текста — читаем экран целиком
    for line in ocr.ocr_best(img, psm=6):
        cost = parse_label(line.text)
        if cost is not None:
            return {"text": line.text.strip(), "cost": cost,
                    "x": line.cx, "y": line.cy, "src": "ocr-screen"}
    return None


def read_button_a11y(ui) -> dict | None:
    """Резерв: текст кнопки из a11y (на экране приза дерево бывает богатым)."""
    if ui.stale:
        return None
    node = ui.find_button("поймать", startswith=True)
    if not node:
        return None
    cost = parse_label(node.text)
    if cost is None:
        return None
    return {"text": node.text.strip(), "cost": cost,
            "x": node.center[0], "y": node.center[1], "src": "a11y"}


def find_spin_button(game, img=None) -> dict | None:
    img = img or screenshot()
    btn = read_button(img)
    if btn:
        return btn
    game.ui.refresh()
    return read_button_a11y(game.ui)


def prize_title(game, img=None) -> str:
    """Название приза: сначала a11y, иначе OCR верхней части экрана."""
    game.ui.refresh()
    if not game.ui.stale:
        cands = []
        for n in game.ui.nodes:
            if not n.visible or n.h < 100:
                continue
            text = n.text.strip()
            low = text.lower()
            if len(text) < 6 or any(c in low for c in CHROME):
                continue
            cands.append((n.center[1], text))
        if cands:
            cands.sort()
            return cands[0][1]
    img = img or screenshot()
    for line in ocr.ocr_best(img, psm=6):
        low = line.text.strip().lower()
        if len(low) < 6 or any(c in low for c in CHROME):
            continue
        if line.cy < img.size[1] * 0.6:
            return line.text.strip()
    return "?"


def wait_spin_done(game, timeout: float = SPIN_TIMEOUT) -> str:
    """Дождаться конца вращения: 'prize' | 'button' | 'timeout'."""
    t0 = time.time()
    stable, last = 0, None
    while time.time() - t0 < timeout:
        time.sleep(POLL)
        img = screenshot()
        game.ui.refresh()
        a11y = read_button_a11y(game.ui)
        seen = "prize" if a11y else ("button" if read_button(img) else "spin")
        stable = stable + 1 if seen == last else 0
        last = seen
        if seen != "spin" and stable >= 1:
            return seen
    return "timeout"


def on_tasks_list(ui) -> bool:
    low = ui.xml.lower()
    return "активные" in low and "выполненные" in low


def find_tile(img, name: str = "лукошко"):
    """Плитка по OCR: ищем строку с нужным названием."""
    for line in ocr.ocr_best(img, psm=11):
        if name in line.text.lower() and 40 < line.h < 200:
            return line
    return None


def game_main_screen(img) -> bool:
    """Главный экран «Морковска»: жёлтая кнопка билета (h 40…120)."""
    return any(40 <= h <= 120 for _, h in yellow_bands(img))


def ensure_lukoshko(game, attempts: int = 4) -> bool:
    """Довести до экрана Лукошка: плитку ищем по OCR, координаты — последний резерв."""
    for _ in range(attempts):
        img = screenshot()
        if find_spin_button(game, img):
            return True
        game.ui.refresh()
        if on_tasks_list(game.ui):
            game.ui.back(wait=2)
            continue
        tile = find_tile(img, "лукошко")
        if tile:
            game.log(f"• тап по плитке «Лукошко» (OCR: {tile.text[:24]!r} @ {tile.cx},{tile.cy})")
            game.ui.tap(tile.cx, tile.cy, wait=5)
            continue
        a11y_tile = game.ui.find("лукошко")
        if a11y_tile and a11y_tile.h > 40:
            game.log("• тап по плитке «Лукошко» (a11y)")
            game.ui.tap_node(a11y_tile, wait=5)
            continue
        if game_main_screen(img):
            game.log("• главный экран игры, плитка не распознана — пробую координаты")
            game.ui.tap(180, 1640, wait=5)
            continue
        if game.goto_morkovsk():
            continue
        return False
    return bool(find_spin_button(game))


def run(max_spins: int, budget: int | None, apply: bool, free_only: bool = False,
        goto: bool = True) -> int:
    game = CarrotCity(dry_run=not apply, verbose=True)
    log = game.log
    state = load_state()
    free_used = state.get("free_spin_used_on") == today()

    if not ocr.available():
        log("• OCR недоступен (нет tesseract или refs/tessdata/rus.traineddata) — "
            "работаю по a11y, координаты кнопок не использую")
    log(f"• free_spin_used_on={state.get('free_spin_used_on')} (сегодня {today()})")

    if not find_spin_button(game):
        if not goto:
            log("• кнопки спинов не видно (нужен --goto или откройте Лукошко вручную)")
            return 2
        log("• ищу экран Лукошка…")
        if not ensure_lukoshko(game):
            log("• не смог открыть «Лукошко с призами» — ничего не делаю")
            return 2

    spins = spent = 0
    for i in range(1, max_spins + 1):
        game.ui.wake()
        btn = find_spin_button(game)
        if not btn:
            log("• кнопки «ПОЙМАТЬ …» не нашлось — стоп (ничего не нажимаю)")
            break
        cost = btn["cost"]
        log(f"• спин #{i}: «{btn['text'][:32]}» ({btn['src']}) @ ({btn['x']},{btn['y']}), цена {cost} 🥕")

        if free_only and cost > 0:
            log("• --free-only: платные спины не крутим — стоп")
            break
        if budget is not None and spent + cost > budget:
            log(f"• бюджет {budget} 🥕 не позволяет (потрачено {spent}) — стоп")
            break
        if not apply:
            log("• [dry-run] не нажимаю; для реального спина нужен --yes")
            break

        game.ui.tap(btn["x"], btn["y"], wait=1.0)
        res = wait_spin_done(game)
        if res == "timeout":
            log("• колесо не остановилось за отведённое время — стоп")
            break

        spins += 1
        spent += cost
        if cost == 0:
            state["free_spin_used_on"] = today()
            free_used = True

        prize = "?"
        if res == "prize":
            prize = prize_title(game)
            nxt = find_spin_button(game)
            if nxt:
                state["spin_price"] = nxt["cost"]
            log(f"   выпало: «{prize[:60]}»")
        else:
            log("   приз не прочитан (экран вернулся к колесу)")

        state.setdefault("prizes", []).append({"date": today(), "title": prize, "cost": cost})
        state["spins_total"] = int(state.get("spins_total", 0)) + 1
        save_state(state)

    log(f"• спинов сделано: {spins}, потрачено морковок: {spent}")
    return 0


def status() -> int:
    game = CarrotCity(dry_run=True, verbose=False)
    img = screenshot()
    bands = yellow_bands(img)
    btn = read_button(img)
    game.ui.refresh()
    a11y_btn = read_button_a11y(game.ui)
    tile = find_tile(img)
    state = load_state()

    print(f"жёлтые полосы: {bands}")
    print(f"OCR кнопки спинов: {btn}")
    print(f"a11y кнопки: {a11y_btn}")
    print(f"плитка «Лукошко» по OCR: {tile}")
    print(f"a11y узлов: {len(game.ui.nodes)} (stale={game.ui.stale}), OCR доступен: {ocr.available()}")
    print(f"free_spin_used_on: {state.get('free_spin_used_on')} (сегодня {today()})")
    print(f"цена платного (state): {state.get('spin_price', '—')}, призов в state: {len(state.get('prizes') or [])}")
    print("вердикт: " + ("экран Лукошка/приза опознан — можно крутить" if (btn or a11y_btn)
                        else "кнопки «ПОЙМАТЬ …» не видно — крутить не буду"))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="реально крутить (иначе только план)")
    ap.add_argument("--max", type=int, default=1, help="максимум спинов за прогон")
    ap.add_argument("--budget", type=int, default=None, help="сколько морковок разрешено потратить (по умолчанию — без лимита, только --max)")
    ap.add_argument("--free-only", action="store_true", help="только бесплатный спин")
    ap.add_argument("--no-goto", dest="goto", action="store_false", help="не навигировать к Лукошку самому")
    ap.add_argument("--status", action="store_true", help="только показать состояние экрана")
    args = ap.parse_args()
    if args.status:
        return status()
    return run(max_spins=args.max, budget=args.budget, apply=args.yes,
               free_only=args.free_only, goto=args.goto)


if __name__ == "__main__":
    sys.exit(main())
