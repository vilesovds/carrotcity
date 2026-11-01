#!/usr/bin/env python3
"""Крутить «Лукошко с призами» — с проверками и без риска купить билет.

Почему не просто «найти жёлтую кнопку»: на главном экране «Морковска» тоже
есть жёлтая кнопка — «КУПИТЬ БИЛЕТ ЗА 55 🥕». Слепой тап по цвету может
купить билет. Поэтому жмём только то, что похоже на кнопку спинов:

    жёлтая полоса высотой >= 120 px и центром y >= 1880
    (экран Лукошка: «ПОЙМАТЬ ПРИЗ» h=162 @ y=1960, «ПОЙМАТЬ ЕЩЁ ЗА 7» h=183 @ y=2105;
     главный экран игры: h=64..87 @ y=1320..1500 — не подходит)

Цена берётся из текста кнопки, когда он есть в a11y (экран приза — там дерево
богатое). На исходном экране Лукошка a11y почти пустой, поэтому цена
определяется так: бесплатный спин ещё не использован сегодня (state.json) →
этот тап бесплатный, иначе цена из `state["spin_price"]` (по умолчанию 7).
OCR для чтения надписи кнопки — следующий шаг (см. AGENTS §9.7).

Запуск:
    python3 scripts/spin_lukoshko.py                 # только показать план
    python3 scripts/spin_lukoshko.py --yes           # бесплатный спин (если есть)
    python3 scripts/spin_lukoshko.py --yes --budget 14 --max 3   # + платные
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from carrotcity import CarrotCity, load_state, save_state, screenshot, today  # noqa: E402

MIN_BUTTON_H = 120      # кнопки спинов заметно выше кнопки «КУПИТЬ БИЛЕТ» (70)
MIN_BUTTON_Y = 1880     # и лежат в самом низу экрана
SPIN_TIMEOUT = 60.0
POLL = 1.5

# подписи интерфейса, которые не могут быть названием приза
CHROME = (
    "морковск", "подробнее о призе", "поймать", "поделиться", "закрыть",
    "условия", "скидка действует", "морковки", "home", "перейти вверх",
    "лукошко", "задания", "правила",
)


def yellow_bands(img, y_from: float = 0.30, min_cover: float = 0.45, min_h: int = 25) -> list[tuple[int, int]]:
    """Все жёлтые горизонтальные полосы: [(центр_y, высота), ...]."""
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


def spin_button(img) -> tuple[int, int] | None:
    """(x, y) кнопки спинов, если экран похож на Лукошко."""
    for cy, hgt in yellow_bands(img):
        if hgt >= MIN_BUTTON_H and cy >= MIN_BUTTON_Y:
            return (540, cy)
    return None


def prize_title(ui) -> str:
    cands = []
    for n in ui.nodes:
        if not n.visible or n.h < 100:
            continue
        text = n.text.strip()
        if len(text) < 6:
            continue
        low = text.lower()
        if any(c in low for c in CHROME):
            continue
        cands.append((n.center[1], text))
    if not cands:
        return "?"
    cands.sort()
    return cands[0][1]


def button_from_a11y(ui):
    for prefix in ("поймать",):
        node = ui.find_button(prefix, startswith=True)
        if node:
            return node
    return None


def cost_from_label(label: str) -> int | None:
    digits = re.findall(r"\d+", label)
    return int(digits[-1]) if digits else None


def wait_spin_done(game, timeout: float = SPIN_TIMEOUT) -> str:
    """Дождаться конца вращения. Возвращает: prize | button | timeout."""
    t0 = time.time()
    stable = 0
    last = None
    while time.time() - t0 < timeout:
        time.sleep(POLL)
        img = screenshot()
        ui_btn = None
        game.ui.refresh()
        if not game.ui.stale:
            ui_btn = button_from_a11y(game.ui)
        band = spin_button(img)
        state = ("prize" if ui_btn else ("button" if band else "spin"))
        stable = stable + 1 if state == last else 0
        last = state
        if state in ("prize", "button") and stable >= 1:
            return "prize" if state == "prize" else "button"
    return "timeout"


def on_tasks_list(ui) -> bool:
    low = ui.xml.lower()
    return "активные" in low and "выполненные" in low


def game_main_screen(img) -> bool:
    """Главный экран «Морковска»: жёлтая кнопка «КУПИТЬ БИЛЕТ» (h≈70, y≈1420)."""
    return any(40 <= h <= 120 and 1150 <= cy <= 1600 for cy, h in yellow_bands(img))


def ensure_lukoshko(game, attempts: int = 4) -> bool:
    """Довести до экрана Лукошка; каждый шаг проверяется заново."""
    for _ in range(attempts):
        img = screenshot()
        if spin_button(img):
            return True
        game.ui.refresh()
        if on_tasks_list(game.ui):
            game.ui.back(wait=2)          # из списка заданий → к началу / в игру
            continue
        tile = game.ui.find("лукошко")
        if tile and tile.h > 40:
            game.log("• тап по плитке «Лукошко» (a11y)")
            game.ui.tap_node(tile, wait=5)
            continue
        if game_main_screen(img):
            game.log("• главный экран игры → тап по плитке «Лукошко» (180,1640)")
            game.ui.tap(180, 1640, wait=5)
            continue
        if game.goto_morkovsk():
            game.ui.tap(180, 1640, wait=5)
            continue
        return False
    return bool(spin_button(screenshot()))


def run(max_spins: int, budget: int, price: int, apply: bool, goto: bool = True) -> int:
    game = CarrotCity(dry_run=not apply, verbose=True)
    state = load_state()
    free_used = state.get("free_spin_used_on") == today()
    price = int(state.get("spin_price", price))
    log = game.log

    log(f"• баланс по состоянию: free_spin_used_on={state.get('free_spin_used_on')}, цена платного={price} 🥕")

    if not spin_button(screenshot()):
        if not goto:
            log("• экран Лукошка не опознан (он рядом, нужен --goto или откройте вручную)")
            return 2
        log("• ищу экран Лукошка…")
        if not ensure_lukoshko(game):
            log("• не смог открыть «Лукошко с призами» — ничего не делаю")
            return 2

    spins = 0
    spent = 0
    for i in range(1, max_spins + 1):
        game.ui.wake()
        img = screenshot()
        btn_a11y = None
        game.ui.refresh()
        if not game.ui.stale:
            btn_a11y = button_from_a11y(game.ui)

        if btn_a11y:
            label = btn_a11y.text.strip()
            cost = cost_from_label(label) or 0
            point = btn_a11y.center
            free = cost == 0
            log(f"• спин #{i}: в a11y «{label[:34]}» @ {point}, цена {cost}")
        else:
            hit = spin_button(img)
            if not hit:
                bands = yellow_bands(img)
                log(f"• жёлтой кнопки спинов нет (полосы: {bands}) — стоп")
                break
            point = hit
            free = not free_used
            cost = 0 if free else price
            log(f"• спин #{i}: кнопка по зрению @ {point}, "
                f"{'бесплатный' if free else f'платный ~{cost} 🥕'}")

        if not free and spent + cost > budget:
            log(f"• бюджет {budget} 🥕 не позволяет (уже потрачено {spent}) — стоп")
            break
        if not apply:
            log("• [dry-run] не нажимаю; для реального спина нужен --yes")
            break

        game.ui.tap(*point, wait=1.0)
        res = wait_spin_done(game)
        if res == "timeout":
            log("• колесо не остановилось за отведённое время — стоп")
            break

        spins += 1
        spent += cost
        if free and not free_used:
            state["free_spin_used_on"] = today()
            free_used = True

        prize = "?"
        if res == "prize":
            game.ui.refresh()
            prize = prize_title(game.ui)
            nxt = button_from_a11y(game.ui)
            if nxt:
                c = cost_from_label(nxt.text)
                if c is not None:
                    state["spin_price"] = c
                    price = c
            log(f"   выпало: «{prize[:60]}»")
        else:
            log("   приз не прочитан (экран вернулся к колесу)")

        state.setdefault("prizes", []).append({"date": today(), "title": prize, "cost": cost})
        state["spins_total"] = int(state.get("spins_total", 0)) + 1
        save_state(state)

    state["spins_total"] = int(state.get("spins_total", 0))
    save_state(state)
    log(f"• спинов сделано: {spins}, потрачено морковок: {spent}")
    return 0


def status() -> int:
    game = CarrotCity(dry_run=True, verbose=False)
    img = screenshot()
    bands = yellow_bands(img)
    btn = spin_button(img)
    game.ui.refresh()
    a11y_btn = None if game.ui.stale else button_from_a11y(game.ui)
    state = load_state()
    print(f"экран: bands={bands}")
    print(f"кнопка спинов по зрению: {btn}")
    if a11y_btn:
        print(f"кнопка в a11y: «{a11y_btn.text.strip()[:40]}» @ {a11y_btn.center}")
    print(f"a11y узлов: {len(game.ui.nodes)} (stale={game.ui.stale})")
    print(f"free_spin_used_on: {state.get('free_spin_used_on')} (сегодня {today()})")
    print(f"цена платного (из state): {state.get('spin_price', '—')}")
    print(f"призов в state: {len(state.get('prizes') or [])}")
    if btn:
        print("вердикт: похоже на экран Лукошка — можно крутить")
    else:
        print("вердикт: экран Лукошка не опознан — крутить не буду")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="реально крутить (иначе только план)")
    ap.add_argument("--max", type=int, default=1, help="максимум спинов за прогон")
    ap.add_argument("--budget", type=int, default=0, help="сколько морковок разрешено потратить (0 = только бесплатный)")
    ap.add_argument("--price", type=int, default=7, help="цена платного спина, если в state её ещё нет")
    ap.add_argument("--no-goto", dest="goto", action="store_false", help="не навигировать к Лукошку самому")
    ap.add_argument("--status", action="store_true", help="только показать состояние экрана")
    args = ap.parse_args()
    if args.status:
        return status()
    return run(max_spins=args.max, budget=args.budget, price=args.price, apply=args.yes, goto=args.goto)


if __name__ == "__main__":
    sys.exit(main())
