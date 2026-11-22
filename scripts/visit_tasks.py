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
from carrotcity import CarrotCity, Node, promo_banner, screenshot  # noqa: E402

VISIT_PREFIX = "посетите"
# Кнопка листа бывает двух видов (9 ноября): «ПОСЕТИТЬ РАЗДЕЛ» и
# «ПОСЕТИТЬ СТРАНИЦУ» (задание «Посетите страницу с товаром от Захара»).
SHEET_ACTION = "посетить "        # «ПОСЕТИТЬ РАЗДЕЛ» / «ПОСЕТИТЬ СТРАНИЦУ»
SHEET_ACTION_OCR = "посетит"      # OCR может съесть пробел/окончание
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

# Вёрстка переносит длинный заголовок карточки на вторую строку: «Посетите
# раздел с товарами» / «для красивой улыбки». Берём продолжение по геометрии:
# та же колонка, сразу под первой строкой (15 ноября без этого две разные
# карточки получали один заголовок и одна из них пропускалась).
CONT_DY = 95            # макс. вертикальный разрыв до второй строки, px
CONT_DX = 160           # макс. сдвиг левого края между строками, px
TITLE_MAX = 110         # длиннее заголовки в карточках не встречаются
# «5 é», «5 7», «74» — награда и мусор от иконки, приклеенные к заголовку
REWARD_TAIL = re.compile(r"\s+\d{1,3}(?:\s+\S{1,3})?$")

# Заголовок карточки задания всегда начинается с глагола в повелительном
# наклонении. По этому признаку OCR-фолбэк отличает заголовок от второй
# строки того же заголовка, таймера и прочего текста списка.
VERB_WORDS = (
    "посетите", "купите", "добавьте", "перейдите", "обменяйте", "заходите",
    "выберите", "подпишитесь", "оформите", "закажите", "скачайте", "привяжите",
    "активируйте", "проверьте", "ознакомьтесь", "найдите", "оплатите",
    "сохраните", "используйте", "поделитесь", "расскажите", "напишите",
)
TITLE_VERBS = re.compile(r"^(" + "|".join(VERB_WORDS) + r")", re.I)
# Тот же набор, но без привязки к началу: OCR приклеивает к заголовку мусор
# от иконки («@Ш> Посетите …», «Га Купите …»), и по `^` карточка не узнавалась.
TITLE_VERBS_ANY = re.compile(r"(" + "|".join(VERB_WORDS) + r")", re.I)


def flat(s: str) -> str:
    """Нормализация текста для сравнения."""
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip().lower()


def clean_title(text: str) -> str:
    """Убрать мусор OCR в начале строки.

    Иконка карточки даёт перед заголовком мусорные буквы: «@Ш> Посетите …»,
    «Га Посетите …», «ВА Купите …». Раньше срезались только НЕ-буквы, и
    «Ш> Посетите …» не проходило проверку глагола — из-за этого задания
    «Посетите раздел» не находились вовсе (5 ноября).
    """
    t = (text or "").strip()
    m = TITLE_VERBS_ANY.search(t)
    if m and m.start() <= 12:
        t = t[m.start():]
    return re.sub(r"^[^A-Za-zА-Яа-яЁё]+", "", t).strip()


def strip_reward(text: str) -> str:
    """Срезать награду «5 🥕», приклеенную OCR-ом к заголовку карточки.

    Пилюля награды стоит на одной строке с заголовком, и `psm 6` часто
    сливает их в одну строку: «Посетите раздел с носками и 5 é»,
    «Посетите раздел с товарами 5 7». Награда — это число (1–3 цифры) в
    конце, за которым иногда остаётся 1–2 знака от морковки. Режем только
    если перед числом остаётся осмысленный (≥12 символов) текст.
    """
    t = (text or "").strip()
    for _ in range(2):
        m = REWARD_TAIL.search(t)
        if not m:
            break
        head = t[: m.start()].rstrip()
        if len(flat(head)) < 12 or not re.search(r"[A-Za-zА-Яа-яЁё]$", head):
            break
        t = head
    return t


def _plain_line(line) -> bool:
    """Строка, которая может продолжать заголовок (не таймер и не награда)."""
    f = flat(line.text)
    if len(f) < 4 or len(f) > 60:
        return False
    if f in IGNORE or NUMERIC.match(f) or DATEISH.match(f):
        return False
    if re.match(r"^\d{1,2}:\d{2}", f):
        return False
    if TITLE_VERBS.match(clean_title(line.text)):
        return False                     # заголовок соседней карточки
    return True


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
    if re.fullmatch(r"[a-z0-9_.:\-]+", low):     # completed_tasks, icon_1 и т.п.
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
    # Только шапка экрана (0.3 с). В начале списка видны табы, а если список
    # прокручен — табы уезжают, остаются «Морковск» и заголовки карточек
    # (3 ноября на этом ломался весь OCR-режим).
    return ocr_list(img)[0]


def ocr_list(img) -> tuple[bool, list[dict]]:
    """Один OCR-проход: (это список заданий?, карточки).

    Раньше на каждый экран было два прохода (шапка + карточки) — 3 с вместо
    1.6 с; на прокрутке это умножается на число экранов.
    """
    top = int(img.height * 0.04)
    crop = img.crop((0, top, img.width, img.height))
    lines = ocr.ocr_best(crop, psm=6)
    texts = [flat(line.text) for line in lines]
    blob = " ".join(texts)
    is_list = ("активн" in blob and "выполненн" in blob) or (
        "морковск" in blob and any(TITLE_VERBS.match(clean_title(t)) for t in texts))
    cards = _cards_from_lines(lines, top)
    return is_list, cards


def _cards_from_lines(lines, top: int) -> list[dict]:
    items = sorted(lines, key=lambda line: line.cy)
    cards: list[dict] = []
    for idx, line in enumerate(items):
        text = clean_title(line.text)
        if not text or not (30 <= line.h <= 300):
            continue
        if not TITLE_VERBS.match(flat(text)):
            continue
        title = strip_reward(text)
        # Вёрстка переносит длинный заголовок на вторую строку:
        #   «Посетите раздел с товарами» / «для красивой улыбки».
        # Без склейки все такие карточки получали ОДИН и тот же заголовок,
        # и `_was_tried` считал вторую уже выполненной — 15 ноября так
        # пропало задание «товары для красивой улыбки» (а `check_gone`
        # по префиксу находил чужую карточку и писал «всё ещё в Активных»).
        for nxt in items[idx + 1: idx + 3]:
            dy = nxt.cy - line.cy
            if dy > CONT_DY:
                break
            if dy < 8 or abs(nxt.x1 - line.x1) > CONT_DX:
                continue                     # другая карточка / другая колонка
            if not _plain_line(nxt):
                continue                     # таймер, награда, заголовок рядом
            tail = re.sub(r"^[^A-Za-zА-Яа-яЁё]+", "", nxt.text.strip()).strip()
            if not tail:
                continue
            if len(flat(title)) + len(flat(tail)) > TITLE_MAX:
                break
            title = f"{title} {tail}".strip()
            break
        y = line.cy + top
        if any(abs(y - c["y"]) < 120 for c in cards):      # та же карточка
            continue
        cards.append({"title": title, "key": key_of(title), "x": line.cx,
                      "y": y, "h": line.h, "visit": is_visit(title), "src": "ocr"})
    return cards


def ocr_cards(img) -> list[dict]:
    """Карточки списка по OCR: заголовок = строка, начавшаяся с глагола.

    Координаты берём из найденной строки — они с этого же кадра, поэтому
    тап попадёт в ту карточку, которую мы только что прочитали.
    """
    # от 8 % высоты: прокрученный список начинается сразу под шапкой,
    # а заголовки карточек всё равно отсекаются по глаголу
    top = int(img.height * 0.08)
    return _cards_from_lines(ocr.ocr_best(img.crop((0, top, img.width, img.height)), psm=6), top)


def read_list(game, img=None, allow_dump: bool = True) -> tuple[bool, list[dict], str]:
    """(это список?, карточки, источник) — максимум один дамп и один скриншот.

    Дамп (~2.5 с) берём только если дерево не помечено устаревшим; иначе
    сразу скриншот + OCR (полоса табов 0.3 с, карточки ~1.1 с).
    """
    if allow_dump and not game.ui.stale and on_tasks_list(game.ui):
        return True, parse_cards(game.ui), "a11y"
    ok, cards = ocr_list(img or screenshot())
    return ok, cards, "ocr"


def list_cards(game) -> tuple[list[dict], str]:
    """Карточки текущего экрана: a11y, иначе OCR."""
    _ok, cards, src = read_list(game)
    return cards, src


def on_screen_list(game) -> bool:
    return read_list(game)[0]


BONUS_TITLE = "заходите в морков"


def _bonus_card_button(img) -> dict | None:
    """Кнопка «ЗАБРАТЬ» в карточке «Заходите в Морковск …» — по OCR.

    Положение карточки плавает: §17.6 — (876,955), 22 ноября — (876,822)
    (заголовок на y≈780). Раньше полоса поиска была жёстко 820…1350, и после
    переезда карточки бонус не находился вообще — три дня без бонуса.
    Теперь полоса широкая (0.22…0.60 H), а кнопку читаем отдельным OCR правого
    края карточки: надпись белая на синей кнопке, `psm 7` + `upscale 4` читает
    её стабильно (проверено на живом экране).
    """
    top, bottom = int(img.height * 0.22), int(img.height * 0.60)
    lines = ocr.ocr_best(img.crop((0, top, img.width, bottom)), psm=6)
    title = next((l for l in lines if BONUS_TITLE in flat(l.text)), None)
    if title is None:
        return None
    cy = title.cy + top
    x0 = int(img.width * 0.62)
    y0 = max(0, cy - 90)
    # Надпись белая на синей кнопке: без бинаризации (threshold) tesseract
    # на живом экране не читает её вовсе — проверено 22 ноября.
    crop = img.crop((x0, y0, img.width, cy + 110))
    for psm, up, th in ((7, 4, 150), (11, 3, None), (6, 3, None)):
        for line in ocr.ocr_lines(crop, psm=psm, upscale=up, threshold=th):
            if "забрать" in flat(line.text):
                return {"x": line.cx + x0, "y": line.cy + y0, "src": "ocr"}
    if "забер" in flat(title.text):          # кнопка склеена со строкой заголовка
        return {"x": min(img.width - 60, title.x2 - 60), "y": cy, "src": "ocr-edge"}
    return None


def _bonus_card_present(img) -> bool:
    """Есть ли на экране карточка «Заходите в Морковск …» (для диагностики)."""
    top, bottom = int(img.height * 0.22), int(img.height * 0.60)
    return any(BONUS_TITLE in flat(l.text)
               for l in ocr.ocr_best(img.crop((0, top, img.width, bottom)), psm=6))


def claim_bonus_card(game, apply: bool = True) -> str:
    """Ежедневный бонус из карточки «Заходите в Морковск …» в «Активных».

    5 ноября выяснилось: бонус живёт НЕ в модалке-канвасе, а в карточке наверху
    списка заданий — жёлтая карточка «Заходите в Морковск каждый день и
    забирайте морковки» с синей кнопкой «ЗАБРАТЬ» справа от второй строки
    (центр ≈ (876,955) на 1080×2400). Карточка держится в списке, пока не
    заберёшь; a11y список обычно не отдаёт → кнопку ищем OCR-ом.

    Возвращает: claimed | absent | dry | failed.
    """
    if not open_tasks_list(game):
        return "failed"
    img = screenshot()
    btn = None
    node = None if game.ui.stale else game.ui.find_label("забрать", min_h=40)
    if node:
        btn = {"x": node.center[0], "y": node.center[1], "src": "a11y"}
    if btn is None:
        btn = _bonus_card_button(img)
    if btn is None:
        if _bonus_card_present(img):
            # Раньше это молча считалось «бонуса нет» — три дня бонус не
            # забирался (22 ноября: карточка уехала наверх).
            print("  ✗ карточка бонуса есть, но кнопка «ЗАБРАТЬ» не прочиталась")
        return "absent"
    print(f"  · ежедневный бонус (карточка): «ЗАБРАТЬ» @ ({btn['x']},{btn['y']}, {btn['src']})")
    if not apply:
        return "dry"
    game.ui.tap(btn["x"], btn["y"], wait=3)
    return "claimed"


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


def open_tasks_list(game, tries: int = 3, force: bool = False) -> bool:
    """Открыть список заданий (быстро: дамп только если он нужен).

    `force=True` — открыть заново, даже если список уже на экране (нужно,
    чтобы вернуться в начало: страница задания каждый раз открывается сверху).
    """
    for i in range(1, tries + 1):
        if not force and read_list(game, allow_dump=False)[0]:
            return True                     # уже на списке (a11y или OCR)
        if promo_banner(screenshot()):
            # Рекламная шторка Ozon Банка поверх игры (17 ноября ломала и
            # навигацию): закрываем и пробуем снова, тапы по плиткам не шлём.
            game.log("• рекламная шторка (Ozon Банк) — закрываю")
            game.dismiss_promo()
            continue
        if game.ui.escape_fortunata():
            continue                        # были на «ФОРТУНАТЕ» — вернулись в игру
        tile = game_tile(game, "задания")
        if tile:
            game.ui.tap_node(tile, wait=2)
        elif tap_tile(game, "задания"):
            pass                            # a11y пуст — плитку нашли OCR-ом
        elif game.goto_morkovsk():
            game.ui.refresh(retries=2)               # свежее дерево главной игры
            tile = game_tile(game, "задания")
            if tile:
                game.ui.tap_node(tile, wait=2)
            elif game.tap_blind_ok():            # поверх могла вылезти реклама
                game.ui.tap(374, 1640, wait=2)       # плитка «Задания» (AGENTS §8.2)
        else:
            return False
        game.ui.stale = True                # дерево — от прошлого экрана
        for _ in range(5):                  # страница рисуется не мгновенно
            time.sleep(1.2)
            if read_list(game, allow_dump=False)[0]:
                return True
        print(f"  [{i}] не удалось открыть список заданий")
    return False


def to_top(game) -> bool:
    """Вернуть список заданий в начало (переоткрыть страницу с нуля).

    Единственный механизм «к началу»: скан вверх больше не делается
    (18 ноября убран второй проход — он тратил ~20–40 с за прогон),
    поэтому после каждого выполненного задания список переоткрывается.
    """
    for _ in range(2):
        game.ui.back(wait=1.5)
        game.ui.stale = True
        if not read_list(game, allow_dump=False)[0]:
            break
    return open_tasks_list(game, force=True)


def scan_active(game, screens: int = 6) -> list[dict]:
    """Собрать карточки списка: проход вниз, затем переоткрыть и ещё проход.

    ВАЖНО (10 ноября): прокручивать список ВВЕРХ свайпом нельзя — свайп вниз
    на этом телефоне система периодически принимает за жест «открыть шторку»
    (пользователь видел, как панель опускается; проверено: 3/8 и даже 8/8
    попыток при разной скорости). Поэтому «наверх» возвращаемся переоткрытием
    страницы заданий (`to_top`: BACK + плитка «Задания»), а не жестом.
    """
    seen: dict[str, dict] = {}
    order: list[str] = []
    dups: dict[str, int] = {}

    def collect(cards: list[dict]) -> None:
        for c in cards:
            # одно и то же название бывает у РАЗНЫХ заданий (§4) —
            # считаем повторы, чтобы в отчёте было их реальное число
            if c["key"] in seen:
                dups[c["key"]] = dups.get(c["key"], 1) + 1
                continue
            seen[c["key"]] = c
            order.append(c["key"])

    def pass_down(limit: int) -> None:
        prev: list[tuple[str, int]] | None = None
        for _ in range(limit):
            ok, cards, _src = read_list(game, allow_dump=False)
            if not ok:
                return
            collect(cards)
            state = [(c["title"], c["y"]) for c in cards]
            if state == prev:
                return                     # страница не двигается — упёрлись
            prev = state
            game.ui.scroll_down(1)         # палец вверх: шторку не открывает
            game.ui.stale = True

    pass_down(screens)
    if to_top(game):
        pass_down(screens)

    cards = [seen[k] for k in order]
    for c in cards:
        c["dups"] = dups.get(c["key"], 1)
    return cards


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


def _was_tried(card: dict, tried: list) -> bool:
    """Эту карточку уже пробовали? Сравниваем название И позицию.

    Названия дублируются («Посетите раздел с товарами для красоты» бывает
    2–3 раза), это разные задания — поэтому одной проверки названия мало,
    иначе второе задание считалось «уже сделанным» и пропускалось.
    """
    for t in tried:
        if isinstance(t, str):                 # совместимость со старыми вызовами
            if same_card(t, card["title"]):
                return True
            continue
        if same_card(t.get("title", ""), card["title"]) and abs(t.get("y", 0) - card["y"]) < 160:
            return True
    return False


def find_card(cards: list[dict], key: str) -> dict | None:
    for c in cards:
        if same_card(c["title"], key):
            return c
    return None


def next_visit_card(game, tried: list, screens: int = 5) -> dict | None:
    """Первая видимая карточка «Посетите …», которой ещё не занимались.

    Смотрим текущий экран и листаем ВНИЗ. Второй проход (вверх) убран
    18 ноября: после каждого выполненного задания `to_top()` переоткрывает
    список с начала, поэтому скан вверх — чистая потеря времени
    (~20–40 с на прогон).
    """
    prev: list[tuple[str, int]] | None = None
    for i in range(screens):
        ok, cards, _src = read_list(game, allow_dump=(i == 0))
        if not ok:
            if i < 2:                        # возможно, открыт лист задания
                game.ui.back(wait=1.5)
                continue
            break
        for c in cards:
            if c["visit"] and not _was_tried(c, tried):
                return c
        state = [(c["title"], c["y"]) for c in cards]
        if state == prev:
            break                            # страница не двигается
        prev = state
        game.ui.scroll_down(1)
        game.ui.stale = True
    return None


def back_to_list(game, tries: int = 3) -> bool:
    for _ in range(tries):
        game.ui.refresh()
        if on_screen_list(game):
            return True
        game.ui.back(wait=2)
    game.ui.refresh()
    return on_screen_list(game)


def sheet_action(game, tries: int = 4) -> dict | None:
    """Кнопка «ПОСЕТИТЬ РАЗДЕЛ» в листе задания.

    Лист открывается 2–3 с и не дампится («could not get idle»), поэтому
    читаем полосу кнопки OCR-ом и ПОЛЛИМ: после тапа по карточке кнопка
    появляется не сразу (5 ноября из-за одного замера в 1.2 с скрипт решал,
    что это «не visit-задание», и уходил назад).
    """
    for i in range(tries):
        if not game.ui.stale:
            node = game.ui.find_button(SHEET_ACTION, startswith=True)
            if node and node.h > 60:
                return {"x": node.center[0], "y": node.center[1],
                        "text": node.text.strip(), "src": "a11y"}
        img = screenshot()
        h = img.height
        # Кнопка листа всегда в самом низу (0.72…1.0 H). Раньше фолбэк читал
        # ВЕСЬ экран и находил заголовок «Посетите страницу с товаром…»
        # (y≈1014) — тап уходил в текст, задание не выполнялось (9 ноября).
        # Полоса 0.60…1.0 для OCR тоже плохая: условия задания её «забивают»,
        # а с 0.78 кнопка читается стабильно (psm 6) — проверил на живом листе.
        for y_from, psm in ((0.78, 6), (0.72, 11)):
            top = int(h * y_from)
            for line in ocr.ocr_best(img.crop((0, top, img.width, h)), psm=psm):
                key = key_of(line.text)
                if (key.startswith(SHEET_ACTION_OCR) and line.h > 30
                        and len(key) <= 30):
                    return {"x": line.cx, "y": line.cy + top,
                            "text": line.text.strip(), "src": "ocr"}
        if i + 1 < tries:
            time.sleep(1.2)
    return None


def sheet_matches(game, title: str) -> bool | None:
    """Тот ли это лист: True / False / None (прочитать не удалось)."""
    key = key_of(title)
    if any(same_card(flat(n.text), key) for n in game.ui.nodes if n.text.strip()):
        return True
    img = screenshot()
    top = img.crop((0, int(img.height * 0.33), img.width, int(img.height * 0.58)))
    blob = " ".join(flat(line.text) for line in ocr.ocr_best(top, psm=6))
    words = [w for w in re.split(r"\W+", key) if len(w) >= 4]
    if not blob or not words:
        return None
    hits = sum(1 for w in words if w in blob)
    return hits / len(words) >= 0.6


def do_visit(game, card: dict, apply: bool) -> str:
    """Выполнить одно задание. Возвращает: done | skipped | not-visit | failed.

    Быстрый путь (4 ноября): после тапа по карточке НЕ делаем дамп — лист
    задания всё равно не дампится («could not get idle»), каждый дамп это
    ~2.5 с и до 4 повторов. Вместо этого ждём 1.2 с и читаем полосу кнопки
    OCR-ом (0.4 с). Дамп — только если OCR ничего не нашёл.
    """
    title = card["title"]
    if not is_visit(title):
        return "not-visit"           # страховка: второй фильтр перед тапом

    if not apply:
        print(f"    [dry-run] тапнул бы карточку «{title[:40]}» @ ({card['x']},{card['y']})")
        return "skipped"
    target = card

    before = sig(screenshot())
    game.ui.tap(target["x"], target["y"], wait=1.8)
    game.ui.stale = True                 # дерево — от списка, а не от листа

    action = sheet_action(game)
    if not action and game.ui.dump_once():
        action = sheet_action(game)          # лист дампится редко, но проверим
    if not action:
        labels = [flat(n.text)[:28] for n in game.ui.nodes if n.text.strip() and n.h > 45][:6]
        print("    ✗ в листе нет «ПОСЕТИТЬ РАЗДЕЛ» — это не visit-задание, назад")
        if labels:
            print(f"      лист: {labels}")
        game.ui.back(wait=2)
        return "not-visit"

    if sheet_matches(game, card["title"]) is False:
        print("    ✗ лист про другое задание — кнопку не жму, назад")
        game.ui.back(wait=2)
        return "skipped"

    game.ui.tap(action["x"], action["y"], wait=3.0)
    time.sleep(1.5)                          # страница товара должна загрузиться
    if sig(screenshot()) == before:
        print("    ✗ экран не изменился после кнопки — назад")
        game.ui.back(wait=2)
        return "failed"

    print(f"    ✓ раздел открылся ({action['text'][:30]}, {action['src']})")
    game.ui.back(wait=1.5)                   # из раздела назад в список заданий
    game.ui.stale = True                     # дерево заведомо устарело
    return "done"


def check_gone(game, title: str, tries: int = 2) -> bool:
    """Ушло ли задание из «Активных» (проверяем на уже нужном чтении списка)."""
    for i in range(tries):
        cards = list_cards(game)[0]
        if not find_card(cards, title):
            print(f"    ✓ «{title[:36]}» ушло из «Активных»")
            return True
        if i + 1 < tries:
            time.sleep(1.5)
            game.ui.refresh()
    print(f"    ✗ «{title[:36]}» всё ещё в «Активных»")
    return False


def run(max_tasks: int, apply: bool) -> int:
    game = CarrotCity(dry_run=not apply, verbose=True)
    if not open_tasks_list(game):
        print("✗ список заданий не открылся — ничего не делаю")
        return 2
    # Список мог быть открыт на прокрученном месте: скан идёт только ВНИЗ,
    # поэтому один раз гарантированно встаём в начало.
    to_top(game)

    if not apply:
        # план: показать весь список (полный скан нужен только для отчёта)
        cards = scan_active(game)
        if not cards:
            print("✗ карточки не прочитались ни из a11y, ни по OCR — не трогаю ничего")
            return 2
        visits = [c for c in cards if c["visit"]]
        n_visit = sum(c.get("dups", 1) for c in visits)
        print(f"в «Активных» карточек: {len(cards)}, из них «Посетите раздел»: {n_visit}")
        for c in cards:
            more = f" ×{c['dups']}" if c.get("dups", 1) > 1 else ""
            print(f"  {'✓' if c['visit'] else '·'} {c['title'][:52]}{more}")
        if not visits:
            print("нечего выполнять: заданий «Посетите раздел» нет (остальные не трогаем)")
            return 0

    stats = {"done": 0, "skipped": 0, "failed": 0, "not-visit": 0}
    tried: list[dict] = []
    last_done: str | None = None
    iterations = 0
    while stats["done"] + stats["skipped"] + stats["not-visit"] < max_tasks:
        iterations += 1
        if iterations > max_tasks * 3 + 3:
            print("слишком много итераций — останавливаюсь")
            break
        card = next_visit_card(game, tried)
        if card is None:
            # Второго прохода по списку больше нет: после каждого выполненного
            # задания `to_top()` и так переоткрывает список с начала, поэтому
            # повторный скан (»поднимаюсь в начало списка (второй проход)»)
            # только тратил время (~20–40 с за прогон).
            print("видимых заданий «Посетите» больше нет")
            break
        tried.append({"title": card["title"], "y": card["y"]})
        print(f"\n→ «{card['title'][:50]}»")
        if last_done:
            check_gone(game, last_done)
            last_done = None
        res = do_visit(game, card, apply=apply)
        stats[res] = stats.get(res, 0) + 1
        last_done = card["title"] if res == "done" else None
        if res == "failed":
            print("останавливаюсь, чтобы не зациклиться")
            break
        if res == "done":
            to_top(game)              # свежая страница с начала: карточки сверху
        elif not open_tasks_list(game):
            print("список заданий потерян — стоп")
            break

    if last_done:
        check_gone(game, last_done)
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
