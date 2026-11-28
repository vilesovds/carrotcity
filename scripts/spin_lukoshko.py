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
import hashlib
import os
import dataclasses
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import carrotcity_ocr as ocr  # noqa: E402
from carrotcity import (CarrotCity, adb, flat_label, load_state,  # noqa: E402
                        promo_banner,
                        save_state, screenshot, today)

SPIN_LABEL = re.compile(r"^[^а-яёa-z]*по[йи]мат", re.I)   # надпись кнопки с начала строки
COST_RE = re.compile(r"(?:за|[з3][аa])\s*([0-9]{1,3})", re.I)   # «за 7», OCR: «3A 7»
FREE_RE = re.compile(r"приз", re.I)                # «ПОЙМАТЬ ПРИЗ» = бесплатно
SPIN_TIMEOUT = 60.0
POLL = 1.5
# варианты предобработки кнопки: (upscale, threshold)
BAND_VARIANTS = ((3, 150), (2, None))

DONE_RE = re.compile(r"(попыт\w*\s+на\s+сегодня|попыт\w*\s+законч|закончил\w*\s+попыт)", re.I)
RETURN_RE = re.compile(r"(вернуться|вернутся|закрыть|понятно|продолжить|к лукошку)", re.I)
IDENT = re.compile(r"^[a-z0-9_.\-]{3,}$", re.I)     # имена картинок/иконок
STATUS_BAR = re.compile(r"\d{1,2}:\d{2}.*(%|₽|@)", re.I)   # «01:20 @ 100%» из шторки
PRIZE_HEADER = re.compile(r"^\W*(призы|призами|призов|ваши билеты|лукошко)\b", re.I)


def looks_like_text(s: str) -> bool:
    """Похоже ли на осмысленный текст приза (а не «68$ &% Призы» от OCR)."""
    letters = sum(1 for c in s if c.isalpha())
    return len(s) >= 6 and letters / len(s) >= 0.55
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


def ocr_regions(img):
    """Области для OCR: жёлтые полосы + низ экрана (вёрстка бывает разной)."""
    w, h = img.size
    for cy, bh in yellow_bands(img, min_h=50):
        top, bottom = max(0, cy - bh // 2 - 14), min(h, cy + bh // 2 + 14)
        yield img.crop((0, top, w, bottom)), top, "ocr-band"
    top = int(h * 0.62)
    yield img.crop((0, top, w, h)), top, "ocr-bottom"


def read_button(img, require_cost: bool = False, fast: bool = False) -> dict | None:
    """Найти кнопку спинов по тексту. Возвращает {text, cost, x, y, src}.

    `require_cost=True` — считать кнопкой только строку с разобранной ценой.
    Так работает ожидание вращения: во время анимации OCR иногда «видит»
    обрывки «ПОЙМАТЬ …», и без этого флага вращение не определялось вовсе.
    """
    w, _ = img.size
    if fast and not yellow_bands(img, min_h=50):
        return None                      # кнопка спина всегда жёлтая
    for crop, offset, src in ocr_regions(img):
        for up, th in BAND_VARIANTS:
            for line in ocr.ocr_lines(crop, psm=7 if src == "ocr-band" else 6,
                                      upscale=up, threshold=th):
                cost = parse_label(line.text)
                if cost is not None:
                    return {"text": line.text.strip(), "cost": cost,
                            "x": min(max(line.cx, 40), w - 40),
                            "y": offset + line.cy, "src": src}
                if not require_cost and SPIN_LABEL.match(line.text.strip()):
                    # Кнопка опознана по тексту, но цифра слиплась с иконкой 🥕
                    # («ПОЙМАТЬ ЗА а»). Не выбрасываем кнопку: цену возьмёт
                    # merge_button/state, а тап безопасен — текст прочитан.
                    return {"text": line.text.strip(), "cost": None,
                            "x": min(max(line.cx, 40), w - 40),
                            "y": offset + line.cy, "src": src}
    return None


PAYOUT_RE = re.compile(r"(получили|начислил|начислен|ваши морковки)", re.I)
# Когда крутить больше нельзя, приложение меняет CTA на «ПОЛУЧИТЬ МОРКОВКИ»
# (ведёт в список заданий). Это не ошибка, а «спинов сегодня нет».
NO_SPINS_RE = re.compile(r"получить морковки", re.I)


def spins_unavailable(img) -> bool:
    """На экране Лукошка вместо «ПОЙМАТЬ …» предложение «ПОЛУЧИТЬ МОРКОВКИ»."""
    crop = img.crop((0, int(img.height * 0.72), img.width, img.height))
    return any(NO_SPINS_RE.search(line.text) for line in ocr.ocr_best(crop, psm=6))


def payout_screen(img) -> bool:
    """Экран выплаты после приза-морковок («Вы получили дополнительные…»)."""
    crop = img.crop((0, int(img.height * 0.30), img.width, int(img.height * 0.70)))
    return any(PAYOUT_RE.search(line.text) for line in ocr.ocr_best(crop, psm=6))


def attempts_over(img) -> bool:
    """Экран «ПОПЫТКИ НА СЕГОДНЯ ЗАКОНЧИЛИСЬ» — спины на сегодня исчерпаны."""
    w, h = img.size
    crop = img.crop((0, int(h * 0.10), w, int(h * 0.40)))
    text = " ".join(l.text for l in ocr.ocr_best(crop, psm=6))
    return bool(DONE_RE.search(text))


def read_return(img, ui=None) -> dict | None:
    """Кнопка «ВЕРНУТЬСЯ В ЛУКОШКО» / «ЗАКРЫТЬ» на промежуточных экранах."""
    if ui is not None and not ui.stale:
        for word in ("вернуться", "закрыть", "понятно", "продолжить"):
            node = ui.find_button(word)
            if node:
                return {"text": node.text.strip(), "x": node.center[0],
                        "y": node.center[1], "src": "a11y"}
    for crop, offset, src in ocr_regions(img):
        for line in ocr.ocr_lines(crop, psm=7 if src == "ocr-band" else 6,
                                  upscale=2, threshold=None):
            if RETURN_RE.search(line.text) and 3 <= len(line.text.strip()) <= 40:
                return {"text": line.text.strip(), "x": line.cx,
                        "y": offset + line.cy, "src": src}
    return None


def merge_button(ocr_btn: dict | None, a11y_btn: dict | None) -> dict | None:
    """Цена: доверяем a11y, если он её видит (OCR путает 7 и 74 из-за иконки 🥕).

    Позиция: берём из OCR (вёрстка может меняться), иначе из a11y.
    """
    if ocr_btn and a11y_btn:
        out = dict(ocr_btn)
        out["cost_ocr"] = ocr_btn["cost"]
        out["cost"] = a11y_btn["cost"]
        out["cost_src"] = "a11y"
        if ocr_btn["cost"] != a11y_btn["cost"]:
            out["text"] = f"{ocr_btn['text']} / a11y: {a11y_btn['text']}"
        return out
    if a11y_btn:
        return dict(a11y_btn, cost_src="a11y")
    if ocr_btn:
        cost = ocr_btn["cost"]
        if cost is None:                   # цифра не прочиталась — решает run()
            return dict(ocr_btn, cost=None, cost_src="ocr-unread")
        if cost > 50:                      # явно мусор OCR, а не цена спина
            return dict(ocr_btn, cost=None, cost_src="ocr-untrusted")
        return dict(ocr_btn, cost=cost, cost_src="ocr")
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


def read_state(game, img=None, a11y: bool = False):
    """Один проход: картинка (+ a11y по запросу) → (img, кнопка).

    4 ноября: дамп в каждом проходе стоил 2.5 с и часто падал на игровых
    экранах. Кнопку ищем только OCR-ом (текст читается), цену уточняет
    merge_button/state.spin_price. Дамп включается флагом `a11y=True`.
    """
    img = img or screenshot()
    a11y_btn = read_button_a11y(game.ui) if (a11y and not game.ui.stale) else None
    return img, merge_button(read_button(img), a11y_btn)


def find_spin_button(game, img=None) -> dict | None:
    return read_state(game, img)[1]


def prize_title(game, img=None, refresh: bool = True, tries: int = 3) -> str:
    """Название приза (с повторами, пока экран дорисовывается).

    Экран приза появляется не сразу: 12–13 ноября в отладке видно, что через
    0.5–2 с после кнопки название ещё не нарисовано и выходит «?».
    Поэтому читаем до 3 раз с паузой; мусор («?», «48 часов y») не принимаем.
    """
    best = "?"
    for attempt in range(tries):
        title = _prize_once(game, img, refresh)
        if _prize_ok(title):
            return title
        if title and title != "?" and best == "?":
            best = title
        if attempt + 1 < tries:
            time.sleep(1.3)
            img = None                      # новый кадр
    return best


def _prize_ok(title: str) -> bool:
    """Похоже ли прочитанное на название приза (а не на «?»/обрывок).

    Отсекаем «48 часов y» (букв мало, а слово-единица времени обрезано) и
    прочие хвосты экрана: нужно ≥ 8 букв и хотя бы одно слово от 4 букв.
    """
    t = (title or "").strip()
    if len(t) < 8:
        return False
    letters = sum(ch.isalpha() for ch in t)
    words = [w for w in re.split(r"[^\wА-Яа-яЁё]+", t) if len(w) >= 4]
    return letters >= 8 and bool(words)


def _prize_once(game, img=None, refresh: bool = True) -> str:
    """Одно чтение названия приза: a11y, затем OCR верхней половины."""
    for attempt in range(1):
        if refresh:
            game.ui.refresh(retries=1)
        if not game.ui.stale:
            cands = []
            for n in game.ui.nodes:
                if not n.visible or n.h < 100:
                    continue
                text = n.text.strip()
                low = text.lower()
                if len(text) < 6 or any(c in low for c in CHROME):
                    continue
                if IDENT.match(text):    # curaprox_1, kitfort_7 — это не приз
                    continue
                if not looks_like_text(text):
                    continue
                cands.append((n.center[1], text))
            if cands:
                cands.sort()
                return cands[0][1]

    img = img or screenshot()
    # верхняя половина: там название приза; полный экран в 2 раза дороже
    crop = img.crop((0, 0, img.width, int(img.height * 0.62)))
    parts: list[str] = []
    for line in ocr.ocr_best(crop, psm=6):
        low = line.text.strip().lower()
        if line.cy < img.size[1] * 0.10 or STATUS_BAR.search(low):
            continue                 # строка состояния телефона, а не приз
        if PRIZE_HEADER.match(low) or not looks_like_text(low):
            continue                 # «Призы»/«ВАШИ БИЛЕТЫ» — заголовки экрана
        if any(c in low for c in CHROME):
            continue                 # интерфейс, а не название
        if line.cy > img.size[1] * 0.6:
            continue
        if parts and line.cy - parts[-1][0] > 110:
            break                            # уже другая смысловая строка
        parts.append((line.cy, line.text.strip()))
        if len(parts) == 3:
            break
    if parts:
        return " ".join(text for _cy, text in parts)
    return "?"


def frame_sig(img) -> str:
    return hashlib.md5(img.convert("L").resize((48, 106)).tobytes()).hexdigest()


# OCR читает «ПОДРОБНЕЕ 0 ПРИЗЕ» (О → 0), поэтому [о0o] необязателен
DETAIL_RE = re.compile(r"подробнее\s*[о0o]?\s*приз", re.I)
# Минимальная длительность спина, после которой вернувшаяся кнопка «ПОЙМАТЬ …»
# считается концом. Нужно для призов-МОРКОВОК: там «ПОДРОБНЕЕ О ПРИЗЕ» НЕ
# показывают (уточнение пользователя, 22 ноября) — есть только кнопка.
# Колесо крутится 15–21 с, а ложные концы (лист приза закрылся → показалось
# колесо с кнопкой) случаются в первые 1–4 с, поэтому порог 8 с их отсчекает.
SPIN_MIN_SECONDS = 8.0


def bottom_marks(img) -> dict:
    """Что видно в нижней части экрана (0.70…1.0 H) — один OCR на кадр.

    Экран приза (по описанию пользователя, 13 ноября): исчезает «ПОЙМАТЬ ЗА 7»
    и появляются «ПОДРОБНЕЕ О ПРИЗЕ» + «ПОЙМАТЬ ЕЩЁ ЗА 7».

    `spin` — именно НАДПИСЬ КНОПКИ (по началу строки, `SPIN_LABEL`): подпись
    таймера «Бесплатный приз можно поймать через …» тоже содержит «поймать»,
    и раньше из-за подстрочного поиска во время вращения с базового экрана
    сразу выходило «спин закончен».
    """
    h = img.height
    band = img.crop((0, int(h * 0.70), img.width, h))
    lines = ocr.ocr_best(band, psm=6)
    texts = [flat_label(line.text) for line in lines]
    txt = " ".join(texts)
    spin = any(SPIN_LABEL.match(t) for t in texts)
    if not spin:
        # Кнопку на экране приза общий проход иногда не читает вовсе
        # («внизу было: «= о <»», 22 ноября): помогает УЗКАЯ полоса кнопки
        # с бинаризацией (psm 7 + threshold 150). Без этого спин с призом-
        # МОРКОВКАМИ (там нет «подробнее о призе») висел до таймаута 30 с.
        for cy, bh in cta_bands(img):
            crop = img.crop((0, max(0, cy - bh // 2 - 14), img.width,
                             min(h, cy + bh // 2 + 14)))
            for up, th in BAND_VARIANTS:
                hit = next((l for l in ocr.ocr_lines(crop, psm=7, upscale=up, threshold=th)
                            if SPIN_LABEL.match(flat_label(l.text))), None)
                if hit is not None:
                    spin = True
                    break
            if spin:
                break
    return {
        "detail": bool(DETAIL_RE.search(txt)),
        "spin": spin,
        "return": any(k in txt for k in ("вернуться", "закрыть", "продолжить", "понятно")),
        # «Бесплатный приз можно поймать через …» бывает только на экране
        # КОЛЕСА (и базовом, и после закрытия листа приза) — на экране приза
        # этой подписи нет. Позволяет отличать «показалось колесо» от приза.
        "wheel": "бесплатный приз" in txt,
        "text": txt,
    }


def cta_bands(img, y_from: float = 0.70, min_h: int = 90):
    """Высокие жёлтые кнопки в нижней части экрана: [(центр_y, высота), …].

    Высота ≥ 90 px отсекает «КУПИТЬ БИЛЕТ ЗА 55» (64–95 px) и мелкие полосы:
    настоящий CTA спина — 160–183 px. Это пиксельная проверка (~2 мс), поэтому
    ею можно опрашивать экран чаще, чем OCR-ом.
    """
    h = img.height
    return [b for b in yellow_bands(img, min_h=min_h) if b[0] > h * y_from]


def tap_at(x: int, y: int) -> None:
    """Один тап по координатам (координаты берём из пикселей/OCR этого же кадра)."""
    adb("shell", "input", "tap", str(int(x)), str(int(y)), timeout=15)


def wait_spin_done(timeout: float = 30.0, save_dir: str | None = None,
                   start_timeout: float = 9.0, tap_y: int | None = None):
    """Ждать завершения спина.

    НАЧАЛО — исчезла жёлтая кнопка внизу. Проверяем ПИКСЕЛИ, а не OCR: `read_button`
    с `require_cost=True` возвращал None и когда цена не читалась
    («ПОЙМАТЬ 3A а»), и это считалось «кнопка пропала» → фаза 2 сразу видела
    старый экран приза. На этом 15 ноября ловились ложные концы спинов: из 15
    записей 7 были дублями/мусором, а тап приходился в ещё крутящееся колесо.

    КОНЕЦ — любой из трёх признаков:
      1) «ВЕРНУТЬСЯ В ЛУКОШКО» / «ЗАКРЫТЬ» (экран выплаты);
      2) «ПОДРОБНЕЕ О ПРИЗЕ» + «ПОЙМАТЬ …» одновременно (обычный приз);
      3) только «ПОЙМАТЬ …», но спин уже идёт ≥ `SPIN_MIN_SECONDS` — приз-МОРКОВКИ
         (22 ноября: у него «подробнее» не показывают вовсе).
    `detail` САМ ПО СЕБЕ концом не считается: во время вращения старый текст
    приза ещё виден (ложные концы 15–16 ноября).

    Возвращает (кадр | None, секунды, started, finished):
      started=False  — кнопка не исчезала: тап не сработал (можно повторить);
      finished=False — маркера конца не дождались (нужно проверить кнопку на кадре).
    """
    t0 = time.time()
    shots = 0
    last_shot_at = -10.0

    def save_shot(img, mark: str) -> None:
        nonlocal shots, last_shot_at
        if not save_dir:
            return
        shots += 1
        last_shot_at = time.time() - t0
        try:
            small = img.copy()
            small.thumbnail((540, 1200))
            small.save(os.path.join(save_dir, f"spin-{shots:02d}.png"))
            print(f"   [debug {time.time() - t0:5.1f}s] кадр {shots} ({mark}) "
                  f"-> {save_dir}/spin-{shots:02d}.png")
        except Exception as exc:                     # noqa: BLE001
            print(f"   [debug] не смог сохранить кадр: {exc}")

    # --- фаза 1: старт (жёлтая кнопка внизу исчезла) ---
    started = False
    img = None
    pending_cy: int | None = None      # новая кнопка, увиденная впервые
    autotapped = False
    while time.time() - t0 < start_timeout:
        time.sleep(0.25)
        img = screenshot()
        if save_dir and time.time() - t0 - last_shot_at >= 1.2:
            save_shot(img, "старт")
        bands = cta_bands(img)
        if not bands:
            started = True
            break
        cy = bands[0][0]
        # Тап был по кнопке ЛИСТА ПРИЗА («ПОЙМАТЬ ЕЩЁ ЗА 7»): он только
        # закрывает лист, а крутить надо уже с колеса. Как только внизу
        # появилась другая высокая жёлтая кнопка (второй кадр подряд на том же
        # месте), жмём её сразу — без повторного чтения экрана. 17 ноября 7 из
        # 8 спинов проходили через «вращение не началось → повтор тапа» (+9 с
        # на спин: ожидание 6.3 с + пауза + новый кадр + OCR).
        if tap_y is not None and not autotapped and abs(cy - tap_y) > 70:
            if pending_cy is not None and abs(cy - pending_cy) <= 20:
                print(f"   · лист приза закрылся — жму кнопку колеса @ "
                      f"({img.width // 2},{cy}), {time.time() - t0:.1f} с")
                tap_at(img.width // 2, cy)
                autotapped = True      # иначе фаза 2 нажмёт ту же кнопку ещё раз
                tap_y = cy
                # Кнопку спина мы нажали сами — значит вращение запущено.
                # Раньше продолжали ждать «исчезновения» кнопки и на живом
                # колесе (28 ноября) ловили высокую жёлтую полосу анимации →
                # «вращение не началось» → лишние тапы и потерянные спины.
                started = True
                break
            pending_cy = cy
            continue
        pending_cy = None

    if not started:
        return None, time.time() - t0, False, False

    # --- фаза 2: конец (экран приза или выплаты) ---
    marks = {"detail": False, "spin": False, "return": False, "text": ""}
    last_ocr = -10.0
    while time.time() - t0 < timeout:
        time.sleep(0.3)
        img = screenshot()
        bands = cta_bands(img)
        # Быстрый предфильтр (пиксели, ~2 мс): кнопки приза жёлтые и высокие
        # (на живом кадре — полоса (2106,162)). OCR полосы (~1 с) запускаем
        # только когда такая кнопка есть, иначе раз в 2 с для «подробнее».
        if bands or time.time() - t0 - last_ocr >= 2.0:
            last_ocr = time.time() - t0
            marks = bottom_marks(img)
        else:
            continue
        # ЛИСТ ПРИЗА ЗАКРЫЛСЯ, ПОКАЗАЛОСЬ КОЛЕСО: внизу высокая кнопка на
        # ДРУГОМ месте, и «ПОДРОБНЕЕ О ПРИЗЕ» нет. Тап по «ПОЙМАТЬ ЕЩЁ ЗА 7»
        # только закрывает лист — крутить надо эту кнопку. Жмём сразу, иначе
        # ждём таймаут 30 с, потом повторный тап (18 ноября так терялось
        # ~30 с на каждый платный спин в этом прогоне).
        # Это КОЛЕСО, а не приз: на нём есть подпись «Бесплатный приз …»,
        # а «ПОДРОБНЕЕ О ПРИЗЕ» нет. На экране приза такой подписи не бывает,
        # поэтому приз-МОРКОВКИ (кнопка без «подробнее») авто-тап не унесёт.
        if (tap_y is not None and not autotapped and bands
                and abs(bands[0][0] - tap_y) > 70 and not marks["detail"]
                and marks["wheel"]):
            cy = bands[0][0]
            print(f"   · лист приза закрылся — жму кнопку колеса @ "
                  f"({img.width // 2},{cy}), {time.time() - t0:.1f} с")
            tap_at(img.width // 2, cy)
            autotapped = True
            tap_y = cy
            time.sleep(0.2)
            continue
        if save_dir and (marks["detail"] or marks["return"] or marks["spin"]
                         or time.time() - t0 - last_shot_at >= 2.0):
            save_shot(img, "приз" if (marks["detail"] or marks["return"]) else "вращение")
        if save_dir:
            print(f"   [debug {time.time() - t0:5.1f}s] подробнее="
                  f"{marks['detail']} кнопка={marks['spin']} "
                  f"возврат={marks['return']}")
        # Конец: экран выплаты ЛИБО вернувшаяся кнопка «ПОЙМАТЬ …». Кнопку
        # принимаем в двух случаях: вместе с «ПОДРОБНЕЕ О ПРИЗЕ» (обычный приз)
        # или одну, но не раньше SPIN_MIN_SECONDS (приз-МОРКОВКИ, у него
        # «подробнее» не рисуют). Порог отсекает ложные концы в первые секунды.
        elapsed = time.time() - t0
        carrot_end = (marks["spin"] and not marks["detail"]
                      and not marks["wheel"] and elapsed >= SPIN_MIN_SECONDS)
        if marks["return"] or (marks["detail"] and marks["spin"]) or carrot_end:
            took = elapsed
            if carrot_end:
                print(f"   · приз без «подробнее о призе» (морковки) — "
                      f"конец по кнопке, {took:.0f} с")
            if took > 20:
                print(f"   · спин занял {took:.0f} с (обычно ~15): "
                      f"экран приза дорисовывался долго")
            return img, took, True, True

    print(f"   · конец спина не распознан за {time.time() - t0:.0f} с "
          f"(внизу было: «{marks['text'][:60]}»)")
    return img, time.time() - t0, True, False



def on_tasks_list(ui) -> bool:
    low = ui.xml.lower()
    return "активные" in low and "выполненные" in low


def find_tile(img, name: str = "лукошко"):
    """Плитка по OCR: подпись плитки целиком («Лукошко»), а не фраза с этим словом.

    Иначе под фильтр попадает кнопка «ВЕРНУТЬСЯ В ЛУКОШКО» (проверено на экране приза).
    Сначала смотрим полосу плиток (0.60…0.82 высоты) — там они читаются
    по отдельности и это в 3 раза дешевле полного экрана.
    """
    rx = re.compile(rf"^\W*{re.escape(name)}\W*$", re.I)
    y0, y1 = int(img.height * 0.60), int(img.height * 0.82)
    for crop, off in ((img.crop((0, y0, img.width, y1)), y0), (img, 0)):
        for line in ocr.ocr_best(crop, psm=11):
            if rx.match(line.text.strip()) and 20 < line.h < 200:
                if off:
                    line = dataclasses.replace(line, y1=line.y1 + off, y2=line.y2 + off)
                return line
    return None


FORTUNATA_RE = re.compile(r"фортуната|ваши билеты", re.I)


def on_fortunata(img) -> bool:
    """Экран «ФОРТУНАТА» (билеты Джекпота): сверху тоже «Морковск»,
    но плиток «Лукошко / Задания» нет. BACK с него возвращает в игру.

    Маркеры — только уникальные для Фортунаты: «КУПИТЬ БИЛЕТ» и «Как играть»
    есть и на главном экране игры, по ним получалось ложное срабатывание.
    """
    return any(FORTUNATA_RE.search(line.text) for line in ocr.ocr_best(img, psm=6))


LUKOSHKO_RE = re.compile(r"лукошк", re.I)


def lukoshko_screen(img, ui=None) -> bool:
    """Мы уже на экране Лукошка (кнопка может быть не видна из-за анимации)."""
    if ui is not None and not ui.stale:
        if any(flat.startswith("лукошко с призами") for flat in (n.text.strip().lower() for n in ui.nodes)):
            return True
    head = img.crop((0, 0, img.width, int(img.height * 0.30)))
    return any(LUKOSHKO_RE.search(line.text) for line in ocr.ocr_best(head, psm=6))


def game_main_screen(img) -> bool:
    """Главный экран «Морковска»: одна широкая жёлтая кнопка (h 40…120) в середине.

    На экране «ПОПЫТКИ НА СЕГОДНЯ ЗАКОНЧИЛИСЬ» тоже есть узкие жёлтые
    кнопки, поэтому дополнительно проверяем, что это не он.
    """
    if attempts_over(img) or on_fortunata(img):
        return False
    return any(40 <= h <= 120 and 1150 <= cy <= 1900 for cy, h in yellow_bands(img))


def ensure_lukoshko(game, attempts: int = 4) -> bool:
    """Довести до экрана Лукошка: плитку ищем по OCR, координаты — последний резерв."""
    for _ in range(attempts):
        img = screenshot()
        if promo_banner(img):
            # Реклама Ozon Банка может вылезти и поверх игры (догоняет после старта).
            game.log("• поверх экрана рекламная шторка (Ozon Банк) — закрываю")
            game.dismiss_promo()
            continue
        if game.ui.on_fortunata:
            # BACK с «ФОРТУНАТЫ» выкидывает в профиль Ozon (проверено 3 ноября),
            # поэтому выходим на главную игры осознанно: goto_morkovsk сам
            # пробует шапку «Морковск», BACK и перезапуск при зацикливании.
            game.log("• экран «ФОРТУНАТА» — выходим на главную игры")
            if not game.goto_morkovsk():
                return False
            continue
        if attempts_over(img):
            game.log("• «ПОПЫТКИ НА СЕГОДНЯ ЗАКОНЧИЛИСЬ» — крутить сегодня больше нельзя")
            return False
        if spins_unavailable(img):
            game.log("• спинов больше нет: приложение предлагает «ПОЛУЧИТЬ МОРКОВКИ»")
            return False
        if find_spin_button(game, img):
            return True
        # a11y здесь не нужен (и на игровых экранах дамп падает по 15 с):
        # всё решаем зрением — возврат/заголовок/кнопка читаются OCR-ом.
        back = read_return(img)
        if back:
            # «ВЕРНУТЬСЯ В ЛУКОШКО» / «ЗАКРЫТЬ» — экран выплаты после спина
            misses = 0
            game.log(f"• промежуточный экран: жму «{back['text'][:28]}» ({back['src']})")
            game.ui.tap(back["x"], back["y"], wait=1.5)
            continue
        if lukoshko_screen(img):
            game.log("• мы уже в Лукошке, кнопка не читается — жду новый кадр")
            time.sleep(2.5)
            continue
        if not game.is_game_home(img):
            # Подстраница игры (список заданий, «ФОРТУНАТА»): BACK у SPA снимает
            # историю маршрутов по одному, поэтому выходим на главную осознанно.
            # Проверка — по зрению: a11y на игровых экранах не дампится.
            game.log("• мы не на главной игры — выходим на главную")
            if not game.goto_morkovsk():
                return False
            continue
        tile = find_tile(img, "лукошко")
        if tile:
            game.log(f"• тап по плитке «Лукошко» (OCR: {tile.text[:24]!r} @ {tile.cx},{tile.cy})")
            game.ui.tap(tile.cx, tile.cy, wait=1.5)
            continue
        a11y_tile = game.ui.find_label("лукошко")
        if a11y_tile:
            game.log("• тап по плитке «Лукошко» (a11y)")
            game.ui.tap_node(a11y_tile, wait=1.5)
            continue
        if game_main_screen(img):
            game.log("• главный экран игры, плитка не распознана — пробую координаты")
            if game.tap_blind_ok():        # поверх могла вылезти реклама
                game.ui.tap(180, 1640, wait=2.0)
            continue
        if game.goto_morkovsk():
            continue
        return False
    return bool(find_spin_button(game))


def run(max_spins: int, budget: int | None, apply: bool, free_only: bool = False,
        goto: bool = True, until_done: bool = False,
        debug_dir: str | None = None) -> int:
    game = CarrotCity(dry_run=not apply, verbose=True)
    log = game.log
    state = load_state()
    free_used = state.get("free_spin_used_on") == today()

    if not ocr.available():
        log("• OCR недоступен (нет tesseract или refs/tessdata/rus.traineddata) — "
            "работаю по a11y, координаты кнопок не использую")
    log(f"• free_spin_used_on={state.get('free_spin_used_on')} (сегодня {today()})")

    if attempts_over(screenshot()):
        log("• «ПОПЫТКИ НА СЕГОДНЯ ЗАКОНЧИЛИСЬ» — крутить больше нечего")
        return 0

    # Бюджет читаем ЗАРАНЕЕ и на главной игры: на экране Лукошка пилюли
    # баланса нет, а уход туда за балансом сбивал навигацию (6 ноября:
    # Лукошко открывалось, скрипт уезжал на главную и кнопку не находил).
    bal_home = None
    if until_done and budget is None:
        if find_spin_button(game):
            game.ui.refresh(retries=1)
            bal_home = game.ui.balance() or game.ui.balance_ocr()
        elif goto and game.goto_morkovsk(attempts=4):
            game.ui.refresh(retries=1)
            bal_home = game.ui.balance() or game.ui.balance_ocr()
            if bal_home is not None:
                state["balance"] = bal_home
                save_state(state)
                log(f"• --until-done: баланс на главной игры {bal_home} 🥕")

    if not find_spin_button(game):
        if not goto:
            log("• кнопки спинов не видно (нужен --goto или откройте Лукошко вручную)")
            return 2
        log("• ищу экран Лукошка…")
        if not ensure_lukoshko(game):
            img_now = screenshot()
            if attempts_over(img_now) or spins_unavailable(img_now):
                log("• крутить сегодня больше нечего (попытки кончились или их нет)")
                return 0
            log("• не смог открыть «Лукошко с призами» — ничего не делаю")
            return 2

    if until_done:
        # Постоянное правило пользователя (3 ноября): «крутить всегда, пока есть
        # морковки и попытки, не спрашивая подтверждения». Бюджет = баланс,
        # прочитанный ДО входа в Лукошко (с Лукошка баланс не читается, а
        # поход за ним на главную ломал экран спинов — 6 ноября).
        game.ui.refresh()
        bal = game.ui.balance()
        if bal is None:
            bal = game.ui.balance_ocr()
        if bal is None:
            bal = bal_home
        if bal is not None:
            budget = bal if budget is None else min(budget, bal)
            state["balance"] = bal
            log(f"• --until-done: остаток {bal} 🥕 (оценка; лимит даёт приложение)")
        else:
            log("• --until-done: баланс не виден, ограничиваю только лимитом попыток")

    spins = spent = 0
    returns = 0
    misses = 0
    retaps = 0            # тапы, которые не запустили вращение (повторяем 2 раза)
    # Правило пользователя (3 ноября): крутить, пока есть морковки и попытки.
    # Бюджет, вычесленный из баланса, нельзя трактовать как «кончились
    # морковки»: баланс не виден на экране приза/Лукошка, а призы-морковки
    # его пополняют (7 ноября скрипт остановился на «бюджет 82 не позволяет»,
    # хотя на счёте было ещё 57 🥕 и попытки). Поэтому:
    #   * бюджет из баланса — только оценка для сообщения;
    #   * жёсткий стоп — только явный --budget или реально не хватает морковок;
    #   * остаток ведём локально: минус цена спина, плюс призы-морковки.
    bal_est = bal_home if bal_home is not None else state.get("balance")
    fixed_budget = budget                # задан пользователем через --budget?
    if until_done and fixed_budget is None:
        budget = None                    # не ограничиваем: лимит даёт приложение
    steps = max_spins * 3 + 3
    for step in range(1, steps + 1):
        if spins >= max_spins:
            break
        i = spins + 1
        t0 = time.time()
        game.ui.wake()
        img, btn = read_state(game)
        if not btn:
            # 14 ноября: последний спин заканчивается НЕ кнопкой «ПОЙМАТЬ …»,
            # а экраном «ПОПЫТКИ НА СЕГОДНЯ ЗАКОНЧИЛИСЬ» с кнопкой
            # «ПЕРЕЙТИ К ФОРТУНАТЕ». Раньше скрипт этого не проверял и
            # несколько раз жал «ВЕРНУТЬСЯ В ЛУКОШКО» по кругу.
            if attempts_over(img) or spins_unavailable(img):
                log("• попытки на сегодня закончились "
                    "(на экране «ПЕРЕЙТИ К ФОРТУНАТЕ») — стоп")
                break
            if misses < 3:
                misses += 1
                log(f"• кнопку не видно ({misses}/3) — беру новый кадр")
                time.sleep(2.0)
                continue
            back = read_return(img, game.ui)
            if back and returns < 3:
                returns += 1
                misses = 0                 # после возврата экран другой — счёт заново
                log(f"• промежуточный экран: жму «{back['text'][:28]}» ({back['src']})")
                game.ui.tap(back["x"], back["y"], wait=2.5)
                continue
            log("• кнопки «ПОЙМАТЬ …» не нашлось — стоп (ничего не нажимаю)")
            break
        cost = btn["cost"]
        if (cost and cost > 0 and btn.get("cost_src") == "ocr"
                and state.get("spin_price") and cost != state["spin_price"]):
            # OCR путает 7 с 6/74 (иконка 🥕 рядом) — цена из a11y надёжнее
            log(f"• OCR прочитал цену {cost}, в state {state['spin_price']} — беру из state")
            cost = int(state["spin_price"])
            btn["cost"] = cost
        if cost is None:
            if re.search(r"приз", btn["text"], re.I):
                cost = 0                       # «ПОЙМАТЬ ПРИЗ» = бесплатный
            elif state.get("spin_price"):
                cost = int(state["spin_price"])
                log(f"• цену не разобрали («{btn['text'][:40]}») — считаю по state: {cost} 🥕")
            else:
                log(f"• цену не разобрали («{btn['text'][:40]}») — не рискую нажимать")
                break
        log(f"• спин #{i}: «{btn['text'][:40]}» ({btn['src']}/{btn['cost_src']}) "
            f"@ ({btn['x']},{btn['y']}), цена {cost} 🥕")

        if free_only and cost > 0:
            log("• --free-only: платные спины не крутим — стоп")
            break
        if fixed_budget is not None and spent + cost > fixed_budget:
            log(f"• --budget {fixed_budget} 🥕 не позволяет (потрачено {spent}) — стоп")
            break
        if cost > 0 and bal_est is not None and bal_est < cost:
            # перед последним словом перечитываем баланс с реального экрана
            real = game.ui.balance() or game.ui.balance_ocr()
            if real is not None:
                bal_est = real
            if bal_est is not None and bal_est < cost:
                log(f"• морковок не хватает (остаток ≈{bal_est} < цена {cost}) — стоп")
                break
        if not apply:
            log("• [dry-run] не нажимаю; для реального спина нужен --yes")
            break

        sig_before = frame_sig(img)
        if debug_dir:
            os.makedirs(debug_dir, exist_ok=True)
            small = img.copy(); small.thumbnail((540, 1200))
            small.save(os.path.join(debug_dir, f"spin-{i:02d}-before.png"))
            log(f"• [debug] кадр до тапа: {debug_dir}/spin-{i:02d}-before.png "
                f"(sig={sig_before[:8]}, кнопка @ {btn['x']},{btn['y']})")
        game.ui.tap(btn["x"], btn["y"], wait=0.35)
        frame, waited, started, finished = wait_spin_done(save_dir=debug_dir,
                                                         tap_y=btn["y"])
        if not started:
            # Жёлтая кнопка внизу не исчезла — тап не сработал. Раньше такой
            # случай молча считался спином (и писал в state старый приз).
            if retaps < 2:
                retaps += 1
                log(f"• вращение не началось за {waited:.1f} с — повторяю тап "
                    f"({retaps}/2)")
                time.sleep(1.0)
                continue
            log(f"• вращение не начинается ({waited:.1f} с) — стоп "
                f"(кнопка «ПОЙМАТЬ» на месте, проверьте экран)")
            break
        if not finished:
            # Маркер конца не появился. Если кнопка «ПОЙМАТЬ …» на последнем
            # кадре на месте — спин так и не запустился (тап мимо), повторяем.
            if retaps < 2 and read_button(frame) is not None:
                retaps += 1
                log(f"• тап не запустил вращение (кнопка на месте) — пробую ещё "
                    f"({retaps}/2)")
                time.sleep(1.0)
                continue
            log("• конец спина не распознан — считаю спин по факту вращения")
        retaps = 0
        if debug_dir:
            small = frame.copy(); small.thumbnail((540, 1200))
            small.save(os.path.join(debug_dir, f"spin-{i:02d}-after.png"))
            log(f"• [debug] кадр после: {debug_dir}/spin-{i:02d}-after.png "
                f"(sig={frame_sig(frame)[:8]}, было {sig_before[:8]})")

        spins += 1
        spent += cost
        misses = 0
        if cost == 0:
            state["free_spin_used_on"] = today()
            free_used = True

        # Дерево a11y — от какого-то прошлого экрана (на экране приза дамп
        # больше не берём). Помечаем устаревшим — иначе `prize_title()` прочитает
        # «приз» из старых узлов (например кнопку «КУПИТЬ БИЛЕТ ЗА 55»).
        game.ui.stale = True
        # Раньше здесь стоял `read_state(game, frame)`: ещё один OCR всего кадра
        # приза (1.5 с на спин) ради уточнения цены из a11y — причём a11y в нём
        # был выключен заведомо, т.е. ветка `cost_src == "a11y"` не срабатывала
        # никогда. 15 ноября на 15 спинов это давало ~22 с впустую.
        prize = prize_title(game, frame, refresh=False)
        log(f"   выпало: «{prize[:60]}»  ({time.time() - t0:.1f} с)")

        if until_done:
            # Баланса на экране приза НЕТ вообще (AGENTS §10.4), поэтому дамп +
            # balance/balance_ocr после каждого спина были чистой потерей:
            # `uiautomator dump` — 2.4 с (а на анимированном экране до 10 с),
            # OCR шапки — 1.4 с. На видео 15 ноября между «приз показан» и
            # следующим тапом проходило 34 с. Теперь остаток ведём локально,
            # а с экрана читаем только если оценки нет совсем.
            real = None
            if bal_est is None:
                try:
                    game.ui.refresh(retries=1)
                    real = game.ui.balance() or game.ui.balance_ocr()
                except Exception:                # noqa: BLE001
                    real = None
            if real is not None:
                bal_est = real
            else:
                # на экране приза баланса нет — считаем локально
                gained = 0
                m = re.search(r"(\d{1,4})\s*морков", prize.lower())
                if m:
                    gained = int(m.group(1))
                if bal_est is not None:
                    bal_est = max(0, bal_est - cost) + gained
                if gained:
                    log(f"• --until-done: приз-морковки +{gained} → остаток ≈{bal_est} 🥕")
            if bal_est is not None:
                state["balance"] = bal_est
                budget = spent + bal_est

        state.setdefault("prizes", []).append({"date": today(), "title": prize, "cost": cost})
        state["spins_total"] = int(state.get("spins_total", 0)) + 1
        save_state(state)
        # Видно, сколько занимает наш собственный цикл и сколько — колесо:
        # «выпало (N с)» — от начала итерации до приза, разница — остальное.
        log(f"   · цикл {time.time() - t0:.1f} с (колесо/ожидание {waited:.1f} с)")
        # Проверку «попытки закончились» больше не делаем отдельным кадром
        # (+1.8 с на спин): в начале следующей итерации она и так первая.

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
    ap.add_argument("--until-done", action="store_true",
                    help="крутить, пока есть попытки и морковки (бюджет = баланс)")
    ap.add_argument("--no-goto", dest="goto", action="store_false", help="не навигировать к Лукошку самому")
    ap.add_argument("--debug-shots", nargs="?", const="shots/spin-debug",
                    default=None, metavar="DIR",
                    help="сохранять кадры до/во время/после спина (по умолчанию shots/spin-debug)")
    ap.add_argument("--status", action="store_true", help="только показать состояние экрана")
    args = ap.parse_args()
    if args.status:
        return status()
    max_spins = args.max
    if args.until_done:
        max_spins = max(max_spins, 30)     # реальный лимит задаёт само приложение
    return run(max_spins=max_spins, budget=args.budget, apply=args.yes,
               free_only=args.free_only, goto=args.goto, until_done=args.until_done,
               debug_dir=args.debug_shots)


if __name__ == "__main__":
    sys.exit(main())
