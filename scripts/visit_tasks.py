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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import carrotcity_ocr as ocr  # noqa: E402
from carrotcity import CarrotCity, Node, screenshot  # noqa: E402

VISIT_PREFIX = "посетите"
SHEET_ACTION = "посетить раздел"
TASK_TABS = ("активные", "выполненные", "архив")
LIST_TOP = 800          # ниже этой строки начинается прокручиваемый список (шапка выше)
SCREENS = 12            # сколько экранов списка просматривать при поиске карточки
REWARD = "morkovka"     # у каждой карточки задания есть награда-морковка

# подписи интерфейса, которые не являются заголовком карточки
IGNORE = {
    "задания", "активные", "выполненные", "архив", "за покупками",
    "условия выполнения задания", "награда", "морковск", "home",
    "перейти вверх", "morkovka", "искать в магазине", "каталог",
}
NUMERIC = re.compile(r"^[\d\s:.,%₽🥕+-]+$|^\d+\s*(из|дней|день|дня)\b", re.I)
DATEISH = re.compile(r"^(до|с|от)\s+\d|\d+\s+(ноябр|декабр|январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр)", re.I)

# Заголовок карточки задания всегда начинается с глагола в повелительном
# наклонении. По этому признаку OCR-фолбэк отличает заголовок от второй
# строки того же заголовка, таймера и прочего текста списка.
TITLE_VERBS = re.compile(
    r"^(посетите|купите|добавьте|перейдите|обменяйте|заходите|выберите|подпишитесь|"
    r"оформите|закажите|скачайте|привяжите|активируйте|проверьте|ознакомьтесь|"
    r"найдите|оплатите|сохраните|используйте|поделитесь|расскажите|напишите)",
    re.I,
)


def flat(s: str) -> str:
    """Нормализация текста для сравнения."""
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip().lower()


def clean_title(text: str) -> str:
    """Убрать мусор OCR в начале строки («№ Посетите …» → «Посетите …»)."""
    return re.sub(r"^[^A-Za-zА-Яа-яЁё]+", "", text or "").strip()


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


def screen_is_tasks(img) -> bool:
    """Тот же экран, но по OCR — когда a11y не отдаёт содержимое.

    3 ноября список заданий периодически дампится в 19 узлов («Морковск /
    Home / Перейти вверх»), хотя на экране видны табы и карточки.
    """
    head = img.crop((0, 0, img.width, int(img.height * 0.36)))
    blob = " ".join(flat(line.text) for line in ocr.ocr_best(head, psm=6))
    return "задани" in blob and ("активн" in blob or "выполненн" in blob)


def ocr_cards(img) -> list[dict]:
    """Карточки списка по OCR: заголовок = строка, начавшаяся с глагола.

    Координаты берём из найденной строки — они с этого же кадра, поэтому
    тап попадёт в ту карточку, которую мы только что прочитали.
    """
    top = int(img.height * 0.34)
    crop = img.crop((0, top, img.width, img.height))
    cards: list[dict] = []
    for line in ocr.ocr_best(crop, psm=6):
        text = clean_title(line.text)
        if not text or not (30 <= line.h <= 300):
            continue
        if not TITLE_VERBS.match(flat(text)):
            continue
        y = line.cy + top
        if any(abs(y - c["y"]) < 120 for c in cards):      # та же карточка
            continue
        cards.append({"title": text, "key": key_of(text), "x": line.cx,
                      "y": y, "h": line.h, "visit": is_visit(text), "src": "ocr"})
    return cards


def list_cards(game) -> tuple[list[dict], str]:
    """Карточки текущего экрана: a11y, а если оно пустое — OCR."""
    cards = parse_cards(game.ui)
    if cards:
        return cards, "a11y"
    return ocr_cards(screenshot()), "ocr"


def on_screen_list(game) -> bool:
    if on_tasks_list(game.ui):
        return True
    return screen_is_tasks(screenshot())


def tap_tile(game, name: str) -> bool:
    """Тап по плитке раздела, найденной OCR-ом (у неё нет текста в a11y)."""
    try:
        from spin_lukoshko import find_tile
    except Exception as exc:                       # noqa: BLE001
        print(f"    ! OCR плитки недоступен: {exc}")
        return False
    line = find_tile(screenshot(), name)
    if not line:
        return False
    game.ui.tap(line.cx, line.cy, wait=3)
    return True


def game_tile(game, name: str):
    """Плитка раздела в «Морковске» из a11y: текст/desc ровно «Задания».

    Подпись на плитке мелкая (h≈36 px), поэтому порог низкий — а вот
    сравнение строгое: `find("задания")` подстрокой ничего не гарантирует.
    """
    return game.ui.find_label(name)


def open_tasks_list(game, tries: int = 4) -> bool:
    for i in range(1, tries + 1):
        game.ui.refresh()
        if on_screen_list(game):
            return True                    # a11y или (если он пуст) OCR
        if game.ui.escape_fortunata():
            continue                       # были на «ФОРТУНАТЕ» — вернулись в игру
        tile = game_tile(game, "задания")
        if tile:
            game.ui.tap_node(tile, wait=3)
        elif tap_tile(game, "задания"):
            pass                           # a11y пуст — плитку нашли OCR-ом
        elif game.goto_morkovsk():
            game.ui.refresh()
            tile = game_tile(game, "задания")
            if tile:
                game.ui.tap_node(tile, wait=3)
            else:
                game.ui.tap(374, 1640, wait=3)   # плитка «Задания» (AGENTS §8.2)
        else:
            return False
        for _ in range(3):                 # страница рисуется не мгновенно
            game.ui.refresh()
            if on_screen_list(game):
                return True
            time.sleep(2)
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
    if on_screen_list(game):
        return True
    return open_tasks_list(game)


def scan_active(game, screens: int = 8) -> list[dict]:
    """Собрать карточки, прокручивая «Активные» (с защитой от вечного скролла)."""
    to_top(game)
    seen: dict[str, dict] = {}
    order: list[str] = []
    last_state: list[tuple[str, int]] = []
    for _ in range(screens):
        game.ui.refresh()
        if not on_screen_list(game):
            break
        cards, _src = list_cards(game)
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


def same_card(a: str, b: str, prefix_min: int = 12) -> bool:
    """Одна ли это карточка.

    Заголовок в карточке часто обрезан многоточием («Посетите раздел с
    ароматическими свечами…»), поэтому кроме равенства допускаем префикс
    разумной длины: иначе карточку, собранную при прокрутке, невозможно
    найти в свежем кадре и скрипт «не видит» задания.
    """
    a, b = key_of(a), key_of(b)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= prefix_min and long.startswith(short)


def find_card(cards: list[dict], key: str) -> dict | None:
    for c in cards:
        if same_card(c["title"], key):
            return c
    return None


def locate_card(game, key: str, screens: int = SCREENS) -> dict | None:
    """Найти карточку по ключу в СВЕЖЕМ дампе, при необходимости прокручивая.

    Возвращает карточку, прочитанную именно в том кадре, где она видна:
    координаты и заголовок согласованы — это и есть второй фильтр
    (тапаем только то, что в этом же дампе читается как «Посетите …»).
    """
    game.ui.refresh()
    if not on_screen_list(game):
        if not back_to_list(game):
            return None
    hit = find_card(list_cards(game)[0], key)
    if hit:
        return _fully_visible(game, key, hit)
    if not to_top(game):
        return None
    last: list[tuple[str, int]] | None = None
    for _ in range(screens):
        game.ui.refresh()
        if not on_screen_list(game):
            return None
        cards = list_cards(game)[0]
        hit = find_card(cards, key)
        if hit:
            return _fully_visible(game, key, hit)
        state = [(c["key"], c["y"]) for c in cards]
        if state == last:
            return None                # список не двигается — карточки нет
        last = state
        game.ui.scroll_down(1)
    return None


def _fully_visible(game, key: str, hit: dict) -> dict:
    """Доскроллить, если карточка прилипла к нижнему/верхнему краю."""
    if 900 <= hit["y"] <= 2050:
        return hit
    game.ui.scroll_down(1) if hit["y"] > 2050 else game.ui.scroll_up(1)
    game.ui.refresh()
    again = find_card(list_cards(game)[0], key)
    return again or hit


def back_to_list(game, tries: int = 3) -> bool:
    for _ in range(tries):
        game.ui.refresh()
        if on_screen_list(game):
            return True
        game.ui.back(wait=2)
    game.ui.refresh()
    return on_screen_list(game)


def sheet_action(game) -> dict | None:
    """Кнопка «ПОСЕТИТЬ РАЗДЕЛ»: сначала a11y, если дамп не дался — OCR.

    Лист задания — нижний sheet с анимацией, `uiautomator dump` на нём часто
    падает («could not get idle»). Тогда надпись читаем зрением: важно не
    жать жёлтую кнопку, не убедившись, что она подписана «ПОСЕТИТЬ РАЗДЕЛ».
    """
    node = game.ui.find_button(SHEET_ACTION)
    if node and node.h > 60:
        return {"x": node.center[0], "y": node.center[1], "text": node.text.strip(), "src": "a11y"}
    for line in ocr.ocr_best(screenshot(), psm=6):
        if key_of(line.text).startswith(SHEET_ACTION) and line.h > 40:
            return {"x": line.cx, "y": line.cy, "text": line.text.strip(), "src": "ocr"}
    return None


def sheet_matches(game, title: str) -> bool | None:
    """Тот ли это лист: True / False / None (прочитать не удалось)."""
    key = key_of(title)
    if any(same_card(flat(n.text), key) for n in game.ui.nodes if n.text.strip()):
        return True
    img = screenshot()
    top = img.crop((0, int(img.height * 0.38), img.width, int(img.height * 0.55)))
    blob = " ".join(flat(line.text) for line in ocr.ocr_best(top, psm=6))
    words = [w for w in re.split(r"\W+", key) if len(w) >= 4]
    if not blob or not words:
        return None
    hits = sum(1 for w in words if w in blob)
    return hits / len(words) >= 0.6


def do_visit(game, card: dict, apply: bool) -> str:
    """Выполнить одно задание. Возвращает: done | skipped | not-visit | failed."""
    title = card["title"]
    if not is_visit(title):
        return "not-visit"           # страховка: второй фильтр перед тапом

    target = locate_card(game, card["title"])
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
        print("    ? a11y не обновился после тапа — читаю лист OCR-ом")

    action = sheet_action(game)
    if not action:
        labels = [flat(n.text)[:28] for n in game.ui.nodes if n.text.strip() and n.h > 45][:6]
        print("    ✗ в листе нет «ПОСЕТИТЬ РАЗДЕЛ» — это не visit-задание, назад")
        if labels:
            print(f"      лист: {labels}")
        game.ui.back(wait=3)
        return "not-visit"

    same = sheet_matches(game, card["title"])
    if same is False:
        print("    ✗ лист про другое задание — кнопку не жму, назад")
        game.ui.back(wait=3)
        return "skipped"

    game.ui.tap(action["x"], action["y"], wait=6)
    after = sig(screenshot())
    game.ui.refresh()
    if sig(screenshot()) == before and after == before:
        print("    ✗ экран не изменился после кнопки — назад")
        game.ui.back(wait=3)
        return "failed"

    print(f"    ✓ раздел открылся ({action['text'][:30]}, {action['src']})")
    back_to_list(game)

    game.ui.refresh()
    still = find_card(list_cards(game)[0], card["title"])
    if still:
        print("    ? карточка всё ещё в «Активных» — проверю после обновления")
        time.sleep(2)
        game.ui.refresh()
        still = find_card(list_cards(game)[0], card["title"])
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
    if not cards:
        print("✗ карточки не прочитались ни из a11y, ни по OCR — не трогаю ничего")
        return 2
    visits = [c for c in cards if c["visit"]]
    print(f"в «Активных» карточек: {len(cards)}, из них «Посетите раздел»: {len(visits)}")
    for c in cards:
        print(f"  {'✓' if c['visit'] else '·'} {c['title'][:52]}")
    if not visits:
        print("нечего выполнять: заданий «Посетите раздел» нет (остальные не трогаем)")
        return 0

    stats = {"done": 0, "skipped": 0, "failed": 0, "not-visit": 0}
    tried: list[str] = []
    for card in visits[:max_tasks]:
        if any(same_card(t, card["title"]) for t in tried):
            continue
        tried.append(card["title"])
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
    game.ui.refresh()
    bal = game.ui.balance()
    if bal is not None:
        print(f"баланс морковок: {bal}")
    return 0 if stats["failed"] == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="реально выполнять (иначе только план)")
    ap.add_argument("--max", type=int, default=10, help="максимум заданий за прогон")
    args = ap.parse_args()
    return run(max_tasks=args.max, apply=args.yes)


if __name__ == "__main__":
    sys.exit(main())
