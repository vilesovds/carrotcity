#!/usr/bin/env python3
"""Задания «Посетите раздел …» — и только они.

Главное правило (баг 2 ноября): карточка тапается ТОЛЬКО если её заголовок,
прочитанный из a11y в этом же шаге, начинается с «Посетите». Никаких
«первая карточка списка», никаких тапов по координатам без подтверждения.
Если заголовки прочитать нельзя — скрипт НЕ тапает вообще.

Дополнительно:
  * перед тапом кнопки в листе задания требуется, чтобы в свежем дампе была
    надпись «ПОСЕТИТЬ РАЗДЕЛ» (жёлтую кнопку по зрению не жмём «наугад»);
  * после выполнения проверяем, что задание ушло из «Активных»;
  * защита от цикла: экранная сигнатура + неизменный набор активных заголовков
    + жёсткий лимит итераций;
  * по умолчанию dry-run (показывает план), реальные тапы — с `--yes`.

Запуск:
    python3 scripts/visit_tasks.py              # план: какие карточки какие
    python3 scripts/visit_tasks.py --yes --max 3  # выполнить до 3 заданий
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from carrotcity import CarrotCity, Node, screenshot  # noqa: E402

VISIT_PREFIX = "посетите"
SHEET_ACTION = "посетить раздел"
TASK_TABS = ("активные", "выполненные", "архив")
LIST_TOP = 800          # ниже этой строки начинается прокручиваемый список (шапка выше)
REWARD = "morkovka"     # у каждой карточки задания есть награда-морковка

# подписи интерфейса, которые не являются заголовком карточки
IGNORE = {
    "задания", "активные", "выполненные", "архив", "за покупками",
    "условия выполнения задания", "награда", "морковск", "home",
    "перейти вверх", "morkovka", "искать в магазине", "каталог",
}
NUMERIC = re.compile(r"^[\d\s:.,%₽🥕+-]+$|^\d+\s*(из|дней|день|дня)\b", re.I)
DATEISH = re.compile(r"^(до|с|от)\s+\d|\d+\s+(ноябр|декабр|январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр)", re.I)


def flat(s: str) -> str:
    """Нормализация текста для сравнения."""
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip().lower()


def key_of(title: str) -> str:
    """Ключ карточки: заголовок без обрезающего многоточия."""
    return flat(title).rstrip("…").strip()


def sig(img) -> str:
    return hashlib.md5(img.convert("L").resize((64, 142)).tobytes()).hexdigest()


def is_visit(title: str) -> bool:
    return key_of(title).startswith(VISIT_PREFIX)


def _is_title_candidate(n: Node) -> bool:
    if not n.visible or n.h < 45 or n.h > 400 or not n.text.strip():
        return False
    low = flat(n.text)
    if len(low) < 8 or low in IGNORE or NUMERIC.match(low) or DATEISH.match(low):
        return False
    if low.endswith("дней") or low.endswith("дня"):
        return False
    return True


def parse_cards(ui) -> list[dict]:
    """Карточки списка заданий: заголовок + точка тапа.

    Группируем узлы по горизонтальным полосам (y-центр), в каждой полосе
    заголовком считаем самый широкий осмысленный текстовый узел.
    """
    rows: dict[int, list[Node]] = {}
    for n in ui.nodes:
        if not n.visible or not (n.text or n.desc):
            continue
        band = n.center[1] // 120
        rows.setdefault(band, []).append(n)

    def has_reward(y: int) -> bool:
        return any(
            REWARD in flat(n.label) and abs(n.center[1] - y) <= 120 for n in ui.nodes
        )

    cards = []
    for band in sorted(rows):
        titles = [n for n in rows[band]
                  if _is_title_candidate(n) and n.center[1] > LIST_TOP and has_reward(n.center[1])]
        if not titles:
            continue
        title = max(titles, key=lambda n: n.w)
        cards.append({
            "title": title.text.strip(),
            "key": key_of(title.text),
            "x": 540,
            "y": title.center[1],
            "h": title.h,
            "visit": is_visit(title.text),
        })
    return cards


def on_tasks_list(ui) -> bool:
    low = ui.xml.lower()
    return all(t in low for t in ("активные", "выполненные")) and "задания" in low


def open_tasks_list(game, tries: int = 3) -> bool:
    for i in range(1, tries + 1):
        game.ui.refresh()
        if on_tasks_list(game.ui):
            return True
        if game.ui.in_game:
            node = game.ui.find("задания")
            if node and node.h > 40:
                game.ui.tap_node(node, wait=3)
            else:
                game.ui.tap(374, 1640, wait=3)   # плитка «Задания» (AGENTS §8.2)
        elif game.ui.has("мой ozon"):
            game.goto_morkovsk()
        else:
            game.goto_morkovsk()
            continue
        game.ui.refresh()
        if on_tasks_list(game.ui):
            return True
        print(f"  [{i}] не удалось открыть список заданий")
    return False


def to_top(game) -> bool:
    """Подняться в начало «Активных».

    Проверено на живом экране: BACK из прокрученного списка возвращает его
    к началу (таб остаётся открытым). Если при этом вышли из списка —
    открываем заново: список тоже открывается с начала.
    """
    game.ui.back(wait=2)
    game.ui.refresh()
    if on_tasks_list(game.ui):
        return True
    return open_tasks_list(game)


def scan_active(game, screens: int = 5) -> list[dict]:
    """Собрать карточки, прокручивая «Активные» (с защитой от вечного скролла)."""
    to_top(game)
    seen: dict[str, dict] = {}
    order: list[str] = []
    last_state: list[tuple[str, int]] = []
    for i in range(screens):
        game.ui.refresh()
        if not on_tasks_list(game.ui):
            break
        cards = parse_cards(game.ui)
        for c in cards:
            if c["key"] not in seen:
                seen[c["key"]] = c
                order.append(c["key"])
        state = [(c["key"], c["y"]) for c in cards]
        if state == last_state:
            break                      # скролл не двигает список — стоп
        last_state = state
        game.ui.scroll_down(1)
    return [seen[k] for k in order]


def back_to_list(game, tries: int = 3) -> bool:
    for _ in range(tries):
        game.ui.refresh()
        if on_tasks_list(game.ui):
            return True
        game.ui.back(wait=2)
    game.ui.refresh()
    return on_tasks_list(game.ui)


def do_visit(game, card: dict, apply: bool) -> str:
    """Выполнить одно задание. Возвращает: done | skipped | not-visit | failed."""
    title = card["title"]
    if not is_visit(title):
        return "not-visit"           # страховка: второй фильтр перед тапом

    game.ui.refresh()
    target = None
    for c in parse_cards(game.ui):
        if c["key"] == card["key"]:
            target = c
            break
    if target is None or not is_visit(target["title"]):
        print(f"    ✗ карточка «{title[:40]}» не перечитывается — пропуск")
        return "skipped"

    if not apply:
        print(f"    [dry-run] тапнул бы карточку «{title[:40]}» @ ({target['x']},{target['y']})")
        return "skipped"

    before = sig(screenshot())
    game.ui.tap(target["x"], target["y"], wait=4)
    game.ui.refresh()
    if game.ui.stale:
        print("    ✗ дамп не обновился после тапа — стоп")
        return "failed"

    action = game.ui.find_button(SHEET_ACTION)
    if not action:
        labels = [flat(n.text)[:28] for n in game.ui.nodes if n.text.strip() and n.h > 45][:6]
        print(f"    ✗ в листе нет «ПОСЕТИТЬ РАЗДЕЛ» — это не visit-задание, назад")
        print(f"      лист: {labels}")
        game.ui.back(wait=3)
        return "not-visit"

    game.ui.tap_node(action, wait=6)
    after = sig(screenshot())
    game.ui.refresh()
    if sig(screenshot()) == before and after == before:
        print("    ✗ экран не изменился после кнопки — назад")
        game.ui.back(wait=3)
        return "failed"

    print(f"    ✓ раздел открылся ({action.text.strip()[:30]})")
    back_to_list(game)

    game.ui.refresh()
    still = [c for c in parse_cards(game.ui) if c["key"] == card["key"]]
    if still:
        print("    ? карточка всё ещё в «Активных» — проверю после обновления")
        time.sleep(2)
        game.ui.refresh()
        still = [c for c in parse_cards(game.ui) if c["key"] == card["key"]]
    if still:
        print("    ✗ задание не ушло из «Активных»")
        return "failed"
    print("    ✓ задание ушло из «Активных»")
    return "done"


def run(max_tasks: int, apply: bool) -> int:
    game = CarrotCity(dry_run=not apply, verbose=True)
    if not open_tasks_list(game):
        print("✗ список заданий не открылся — ничего не делаю")
        return 2

    cards = scan_active(game)
    if not cards and (game.ui.stale or len(game.ui.nodes) < 20):
        print("✗ a11y не отдаёт список (пустой / устаревший дамп) — карточки не трогаю")
        return 2
    visits = [c for c in cards if c["visit"]]
    print(f"в «Активных» карточек: {len(cards)}, из них «Посетите раздел»: {len(visits)}")
    for c in cards:
        print(f"  {'✓' if c['visit'] else '·'} {c['title'][:52]}")
    if not visits:
        print("нечего выполнять: заданий «Посетите раздел» нет (остальные не трогаем)")
        return 0

    stats = {"done": 0, "skipped": 0, "failed": 0, "not-visit": 0}
    tried: set[str] = set()
    for card in visits[:max_tasks]:
        if card["key"] in tried:
            continue
        tried.add(card["key"])
        print(f"\n→ «{card['title'][:50]}»")
        res = do_visit(game, card, apply=apply)
        stats[res] = stats.get(res, 0) + 1
        if res == "failed":
            print("останавливаюсь, чтобы не зациклиться")
            break
        if not open_tasks_list(game):
            print("список заданий потерян — стоп")
            break

    print("\nитог: " + ", ".join(f"{k}={v}" for k, v in stats.items()))
    print("выполнено заданий «Посетите»: " + str(stats["done"]))
    return 0 if stats["failed"] == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="реально выполнять (иначе только план)")
    ap.add_argument("--max", type=int, default=10, help="максимум заданий за прогон")
    args = ap.parse_args()
    return run(max_tasks=args.max, apply=args.yes)


if __name__ == "__main__":
    sys.exit(main())
