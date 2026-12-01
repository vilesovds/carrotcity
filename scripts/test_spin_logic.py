#!/usr/bin/env python3
"""Тесты scripts/spin_lukoshko.py — БЕЗ телефона.

Проверяем главное:
  * кнопка спинов ищется по ТЕКСТУ (OCR), а не по координатам — поэтому
    работает при любом её положении на экране;
  * «КУПИТЬ БИЛЕТ ЗА 55 🥕» не считается кнопкой спина, даже если стоит
    ровно там, где обычно «ПОЙМАТЬ ЗА 7»;
  * цена берётся из надписи («ПОЙМАТЬ ЗА 7» → 7), мусор от OCR терпится.

    python3 scripts/test_spin_logic.py
"""

from __future__ import annotations

import importlib.util
import os
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import carrotcity_ocr as ocr  # noqa: E402

YELLOW = (255, 197, 36)
BG = (78, 0, 222)
_FONT_CANDIDATES = (
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",              # Arch/Manjaro
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",  # Debian/Ubuntu
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",           # Fedora
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",     # macOS
)
FONT = next((p for p in _FONT_CANDIDATES if os.path.exists(p)), _FONT_CANDIDATES[0])


def load():
    spec = importlib.util.spec_from_file_location("sl", os.path.join(HERE, "spin_lukoshko.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sl = load()


def screen(button_text: str | None = None, y: int = 1960, h: int = 162, size: int = 62) -> Image.Image:
    """Экран 1080×2400 с жёлтой кнопкой в произвольном месте."""
    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    if button_text is None:
        return img
    d.rectangle([36, y - h // 2, 1044, y + h // 2], fill=YELLOW)
    f = ImageFont.truetype(FONT, size)
    w = d.textlength(button_text, font=f)
    d.text(((1080 - w) / 2, y - size * 0.62), button_text, font=f, fill=(38, 28, 8))
    return img


def test_bands():
    assert [c for c, _ in sl.yellow_bands(screen("X", y=1960))] == [1960]
    assert sl.yellow_bands(screen(None)) == []
    print("ok: поиск жёлтых полос")


def test_position_does_not_matter():
    """Кнопка может быть где угодно — находим по тексту."""
    if not ocr.available():
        print("skip: OCR недоступен (нет refs/tessdata/rus.traineddata)")
        return
    for y in (700, 1400, 1960, 2200):
        btn = sl.read_button(screen("ПОЙМАТЬ ЗА 7", y=y))
        assert btn and btn["cost"] == 7, (y, btn)
        assert abs(btn["y"] - y) < 60, (y, btn)
    print("ok: «ПОЙМАТЬ ЗА 7» находится на любой позиции (y=700/1400/1960/2200)")


def test_ticket_button_not_pressed():
    """«КУПИТЬ БИЛЕТ ЗА 55» — не кнопка спина, даже на месте кнопки спина."""
    if not ocr.available():
        print("skip: OCR недоступен")
        return
    for y in (1429, 1960):
        assert sl.read_button(screen("КУПИТЬ БИЛЕТ ЗА 55", y=y, h=87)) is None, y
    print("ok: «КУПИТЬ БИЛЕТ ЗА 55» не считается кнопкой спина (в т.ч. в позиции спина)")


def test_free_and_paid():
    if not ocr.available():
        print("skip: OCR недоступен")
        return
    assert sl.read_button(screen("ПОЙМАТЬ ПРИЗ", y=1960))["cost"] == 0
    assert sl.read_button(screen("ПОЙМАТЬ ЕЩЁ ЗА 7", y=2105, h=183))["cost"] == 7
    assert sl.read_button(screen("ПОЙМАТЬ ЗА 12", y=1900))["cost"] == 12
    print("ok: «ПОЙМАТЬ ПРИЗ» → 0, «ПОЙМАТЬ ЕЩЁ ЗА 7» → 7, «ПОЙМАТЬ ЗА 12» → 12")


def test_parse_label_tolerates_ocr_noise():
    assert sl.parse_label("ПОЙМАТЬ ЗА 7") == 7
    assert sl.parse_label("| ПОЙМАТЬ 3A 7} ;") == 7
    assert sl.parse_label("_ ПОЙМАТЬЗА а") is None          # цифру не разобрали
    assert sl.parse_label("ПОЙМАТЬ ПРИЗ") == 0
    assert sl.parse_label("КУПИТЬ БИЛЕТ ЗА 55") is None
    assert sl.parse_label("Бесплатный приз можно поймать через 00:35") is None
    print("ok: разбор надписи кнопки, терпимость к мусору OCR")


def test_attempts_over_screen():
    """Экран «ПОПЫТКИ НА СЕГОДНЯ ЗАКОНЧИЛИСЬ» распознаётся, и это не главный экран."""
    if not ocr.available():
        print("skip: OCR недоступен")
        return
    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    f_big = ImageFont.truetype(FONT, 64)
    f_btn = ImageFont.truetype(FONT, 56)
    for text, y in (("ПОПЫТКИ НА", 422), ("СЕГОДНЯ", 518), ("ЗАКОНЧИЛИСЬ", 602)):
        w = d.textlength(text, font=f_big)
        d.text(((1080 - w) / 2, y - 40), text, font=f_big, fill=(255, 255, 255))
    d.rectangle([36, 1933 - 30, 1044, 1933 + 30], fill=YELLOW)
    d.rectangle([36, 2018 - 47, 1044, 2018 + 47], fill=YELLOW)
    w = d.textlength("ПЕРЕЙТИ К ФОРТУНАТЕ", font=f_btn)
    d.text(((1080 - w) / 2, 1990), "ПЕРЕЙТИ К ФОРТУНАТЕ", font=f_btn, fill=(38, 28, 8))
    assert sl.attempts_over(img), "экран «попытки закончились» не распознан"
    assert not sl.game_main_screen(img), "экран «попытки закончились» принят за главный"
    print("ok: «ПОПЫТКИ НА СЕГОДНЯ ЗАКОНЧИЛИСЬ» распознаётся и не путается с главным экраном")


def test_tile_exact_match():
    """«ВЕРНУТЬСЯ В ЛУКОШКО» — не плитка «Лукошко»."""
    if not ocr.available():
        print("skip: OCR недоступен")
        return
    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 56)
    w = d.textlength("ВЕРНУТЬСЯ В ЛУКОШКО", font=f)
    d.text(((1080 - w) / 2, 2050), "ВЕРНУТЬСЯ В ЛУКОШКО", font=f, fill=(255, 255, 255))
    assert sl.find_tile(img) is None, sl.find_tile(img)
    print("ok: плитка ищется по точному названию, «ВЕРНУТЬСЯ В ЛУКОШКО» не подходит")


def test_prize_label_not_confused_with_button():
    """Строка таймера «…поймать через 00:35» не должна считаться кнопкой."""
    assert sl.parse_label("Бесплатный приз можно поймать через 00:35:08") is None
    print("ok: подпись таймера не путается с кнопкой")


def test_unreadable_price_keeps_button():
    """Цифра слиплась с иконкой («ПОЙМАТЬ ЗА а») — кнопку не выбрасываем.

    Тап по ней безопасен (текст «ПОЙМАТЬ …» прочитан), а цену подставит
    merge_button/state — иначе скрипт останавливался на каждом втором спине.
    """
    btn = sl.read_button(screen("ПОЙМАТЬ ЗА а"))
    assert btn is not None, "кнопка потеряна из-за нечитаемой цены"
    assert btn["cost"] is None, btn
    assert sl.read_button(screen("Бесплатный приз можно поймать через 00:35")) is None
    print("ok: нечитаемая цена не выбрасывает кнопку, подпись таймера не кнопка")


def test_prize_title_skips_chrome():
    """Название приза не должно браться из строки состояния или заголовка «Призы»."""
    from PIL import ImageDraw, ImageFont

    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 44)
    d.text((60, 40), "01:41 @ 100%", font=f, fill=(255, 255, 255))      # шторка
    d.text((80, 1000), "СКИДКА 20% НА СЛАДОСТИ", font=f, fill=(255, 255, 255))
    d.text((300, 640), "Призы", font=f, fill=(255, 255, 255))

    class Ui:
        stale = True
        nodes: list = []

    class G:
        ui = Ui()
        def log(self, *_a):
            pass

    title = sl.prize_title(G(), img, refresh=False)
    assert "СЛАДОСТИ" in title, title
    print("ok: приз читается не из строки состояния и не из заголовка «Призы»")


def test_prize_quality_gate():
    """«?» и обрывки не считаются названием приза (12–13 ноября)."""
    import spin_lukoshko as S
    bad = ["?", "", "48 часов y", "5", "…"]
    good = ["СКИДКА 20% НА ПОЛЕЗНЫЕ ДЕСЕРТЫ", "100 ВАУ-БАЛЛОВ",
            "СКИДКА 15% НА ТОВАРЫ ДЛЯ КРАСОТЫ"]
    for t in bad:
        assert not S._prize_ok(t), f"мусор принят за приз: {t!r}"
    for t in good:
        assert S._prize_ok(t), f"нормальный приз отвергнут: {t!r}"
    print("ok: «?» и обрывки не принимаются за название приза")


def prize_screen(with_button: bool = True, detail: bool = True) -> Image.Image:
    """Экран приза: описание «ПОДРОБНЕЕ О ПРИЗЕ» и (не всегда) «ПОЙМАТЬ ЕЩЁ ЗА 7»."""
    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 46)
    if detail:
        d.text((120, 1760), "ПОДРОБНЕЕ О ПРИЗЕ", font=f, fill=(255, 255, 255))
    if with_button:
        d.rectangle([36, 2020, 1044, 2200], fill=YELLOW)
        fb = ImageFont.truetype(FONT, 62)
        d.text((250, 2070), "ПОЙМАТЬ ЕЩЁ ЗА 7", font=fb, fill=(38, 28, 8))
    return img


def test_spin_end_needs_button_back():
    """Конец спина — «подробнее» И «поймать» вместе (баг 15 ноября).

    Во время вращения старый текст приза ещё виден, и старое условие
    (`detail or spin or return`) засчитывало конец через ~4–5 с — половина
    записей в state.json была дублями, а тап уходил в крутящееся колесо.
    """
    spinning = sl.bottom_marks(prize_screen(with_button=False))
    assert spinning["detail"] and not spinning["spin"], spinning
    done = sl.bottom_marks(prize_screen(with_button=True))
    assert done["detail"] and done["spin"], done
    print("ok: конец спина — «подробнее» + «поймать» вместе, не «подробнее» в одиночку")


def test_wait_spin_done_ignores_old_prize_screen():
    """Функциональная проверка wait_spin_done на последовательности кадров.

    Кадры: CTA на месте → колесо (CTA нет) → старый приз с «ПОДРОБНЕЕ О ПРИЗЕ»
    (кнопки ещё нет) → старый приз → приз с вернувшейся кнопкой. Конец должен
    засчитаться ТОЛЬКО на последнем, иначе — дубли призов (15 ноября).
    """
    frames = [prize_screen(with_button=True),
              prize_screen(with_button=False),
              prize_screen(with_button=False),
              prize_screen(with_button=False),
              prize_screen(with_button=False),
              prize_screen(with_button=True)]
    left = list(frames)

    def fake_shot():
        return left.pop(0) if len(left) > 1 else left[0]

    old = sl.screenshot
    sl.screenshot = fake_shot
    try:
        frame, took, started, finished = sl.wait_spin_done(timeout=15, start_timeout=5)
    finally:
        sl.screenshot = old
    assert started, "старт не распознан"
    assert finished, "конец не распознан"
    assert took > 0.6, f"конец засчитан слишком рано: {took:.1f} с"
    print("ok: wait_spin_done не считает концом старый экран приза")


def tall_button(y: int, text: str = "ПОЙМАТЬ ЕЩЁ ЗА 7") -> Image.Image:
    """Экран с одной высокой жёлтой кнопкой в позиции y (CTA спина)."""
    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([36, y - 91, 1044, y + 91], fill=YELLOW)
    f = ImageFont.truetype(FONT, 62)
    w = d.textlength(text, font=f)
    d.text(((1080 - w) / 2, y - 40), text, font=f, fill=(38, 28, 8))
    return img


def test_autotap_wheel_button_after_prize_sheet():
    """Лист приза закрылся — кнопку колеса жмём сразу, без повторного чтения.

    17 ноября 7 из 8 спинов проходили через «вращение не началось → повтор
    тапа» (+9 с на спин): тап по «ПОЙМАТЬ ЕЩЁ ЗА 7» только закрывает лист
    приза, а крутить надо с колеса.
    """
    frames = [tall_button(2119),          # лист приза: кнопка на 2119
              tall_button(2119),          # (ещё кадр листа)
              tall_button(1960),          # лист закрывается → кнопка колеса 1960
              tall_button(1960),          # она же (второй кадр — можно жать)
              Image.new("RGB", (1080, 2400), BG),   # вращение: кнопки нет
              prize_screen(with_button=True)]       # приз
    left = list(frames)
    taps = []

    def fake_shot():
        return left.pop(0) if len(left) > 1 else left[0]

    old_shot, old_tap = sl.screenshot, sl.tap_at
    sl.screenshot = fake_shot
    sl.tap_at = lambda x, y: taps.append((x, y))
    try:
        frame, took, started, finished = sl.wait_spin_done(
            timeout=15, start_timeout=9, tap_y=2119)
    finally:
        sl.screenshot, sl.tap_at = old_shot, old_tap
    assert started and finished, (started, finished)
    assert len(taps) == 1, taps
    assert abs(taps[0][1] - 1960) < 25, taps
    print("ok: после листа приза кнопка колеса нажимается сразу (без повторного чтения)")


def wheel_screen(show_button: bool = True) -> Image.Image:
    """Экран колеса: тёмный фон, кнопка ниже (y≈1960), подпись «Бесплатный приз…».

    Подпись важна: по ней код отличает колесо от экрана приза.
    """
    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 40)
    d.text((60, 2140), "Бесплатный приз можно поймать через 05:19:19", font=f,
           fill=(230, 210, 255))
    if not show_button:
        return img
    d.rectangle([36, 1880, 1044, 2040], fill=YELLOW)
    fb = ImageFont.truetype(FONT, 62)
    d.text((330, 1925), "ПОЙМАТЬ ЗА 7", font=fb, fill=(38, 28, 8))
    return img


def test_autotap_in_phase2_after_sheet_closes():
    """Лист приза закрылся уже в фазе 2 — жмём кнопку колеса, не ждём 30 с.

    18 ноября: кнопка листа исчезает за один кадр (фаза 1 сразу «стартовала»),
    потом появляется КОЛЕСО с кнопкой ниже. Старый код ждал маркер конца
    30 с, потом делал повторный тап с новым чтением экрана (~33 с на спин).
    """
    frames = [tall_button(2119),                 # лист приза (тап сюда)
              Image.new("RGB", (1080, 2400), BG),  # лист закрылся — кнопки нет
              wheel_screen(True),                # колесо с кнопкой ниже
              wheel_screen(True),
              Image.new("RGB", (1080, 2400), BG),  # вращение
              prize_screen(with_button=True)]      # приз
    left = list(frames)
    taps = []

    def fake_shot():
        return left.pop(0) if len(left) > 1 else left[0]

    old_shot, old_tap = sl.screenshot, sl.tap_at
    sl.screenshot = fake_shot
    sl.tap_at = lambda x, y: taps.append((x, y))
    try:
        frame, took, started, finished = sl.wait_spin_done(
            timeout=20, start_timeout=6, tap_y=2119)
    finally:
        sl.screenshot, sl.tap_at = old_shot, old_tap
    assert started and finished, (started, finished)
    assert len(taps) == 1 and abs(taps[0][1] - 1960) < 30, taps
    assert took < 10, f"спин ждал слишком долго: {took:.1f} с"
    print("ok: в фазе 2 кнопка колеса нажимается сразу (без ожидания таймаута)")


def test_carrot_prize_ends_by_button_without_detail():
    """Приз-МОРКОВКИ: «ПОДРОБНЕЕ О ПРИЗЕ» не рисуют, есть только «ПОЙМАТЬ …».

    Уточнение пользователя 22 ноября. Старое правило (detail И spin) в этом
    случае ждало 30 с, потом «кнопка на месте» → повторный тап, т.е. приз
    терялся, а следующий спин тратил попытку.
    """
    frames = [tall_button(2119),                      # лист приза (тап сюда)
              Image.new("RGB", (1080, 2400), BG),     # колесо: кнопки нет
              tall_button(2105, "ПОЙМАТЬ ЕЩЁ ЗА 7")]  # приз-морковки: только кнопка
    left = list(frames)
    taps = []

    def fake_shot():
        return left.pop(0) if len(left) > 1 else left[0]

    old_shot, old_tap, old_min = sl.screenshot, sl.tap_at, sl.SPIN_MIN_SECONDS
    sl.screenshot = fake_shot
    sl.tap_at = lambda x, y: taps.append((x, y))
    sl.SPIN_MIN_SECONDS = 1.0          # порог сокращён, чтобы тест был быстрым
    try:
        frame, took, started, finished = sl.wait_spin_done(
            timeout=15, start_timeout=5, tap_y=2119)
    finally:
        sl.screenshot, sl.tap_at, sl.SPIN_MIN_SECONDS = old_shot, old_tap, old_min
    assert started and finished, (started, finished)
    assert took >= 1.0, f"конец засчитан раньше порога: {took:.1f} с"
    assert not taps, f"лишний тап по призу: {taps}"
    print("ok: приз-морковки — конец по кнопке «ПОЙМАТЬ» без «подробнее»")


def test_prize_button_elsewhere_is_not_autotapped():
    """Кнопка приза в другом месте НЕ должна «уезжать» в авто-тап.

    Раньше авто-тап ловил любую высокую кнопку на другом месте до появления
    «подробнее» — с призом-морковками это означало «забрать приз и сразу
    начать следующий спин».
    """
    frames = [tall_button(2119),
              Image.new("RGB", (1080, 2400), BG),
              tall_button(1960, "ПОЙМАТЬ ЕЩЁ ЗА 7")]
    left = list(frames)
    taps = []

    def fake_shot():
        return left.pop(0) if len(left) > 1 else left[0]

    old_shot, old_tap, old_min = sl.screenshot, sl.tap_at, sl.SPIN_MIN_SECONDS
    sl.screenshot = fake_shot
    sl.tap_at = lambda x, y: taps.append((x, y))
    sl.SPIN_MIN_SECONDS = 1.0
    try:
        frame, took, started, finished = sl.wait_spin_done(
            timeout=15, start_timeout=5, tap_y=2119)
    finally:
        sl.screenshot, sl.tap_at, sl.SPIN_MIN_SECONDS = old_shot, old_tap, old_min
    assert started and finished, (started, finished)
    assert not taps, f"авто-тап сработал на призе: {taps}"
    print("ok: после порога кнопка приза в другом месте не тапается, а засчитывается")


def test_bottom_marks_reads_button_via_narrow_band():
    """Если общий OCR полосы не прочитал кнопку («= о <»), её читает узкая полоса.

    22 ноября два спина так и висели 31 с: приз-морковки, «подробнее» нет,
    а надпись «ПОЙМАТЬ ЕЩЁ ЗА 7» общий проход не увидел.
    """
    img = prize_screen(with_button=True)
    old_best = sl.ocr.ocr_best
    sl.ocr.ocr_best = lambda *a, **kw: []      # имитируем мусор вместо текста
    try:
        marks = sl.bottom_marks(img)
    finally:
        sl.ocr.ocr_best = old_best
    assert marks["spin"], marks
    assert not marks["detail"], marks
    assert not marks["wheel"], marks
    print("ok: кнопку «ПОЙМАТЬ» ловит узкий проход, даже когда общий не смог")


def test_autotap_counts_as_started():
    """После авто-тапа кнопки колеса спин СЧИТАЕТСЯ запущенным.

    28 ноября: тап по кнопке колеса сделан, а фаза 1 продолжала ждать
    «исчезновения» кнопки, видела высокую жёлтую полосу анимации колеса →
    started=False → «вращение не началось» → лишние тапы и потерянный спин.
    """
    frames = [tall_button(2119),              # лист приза (тап сюда)
              tall_button(2119),
              tall_button(1960),              # кнопка колеса
              tall_button(1960),              # авто-тап здесь
              tall_button(1960),              # полоса «анимации» остаётся
              prize_screen(with_button=True)] # приз с «подробнее»
    left = list(frames)
    taps = []

    def fake_shot():
        return left.pop(0) if len(left) > 1 else left[0]

    old_shot, old_tap = sl.screenshot, sl.tap_at
    sl.screenshot = fake_shot
    sl.tap_at = lambda x, y: taps.append((x, y))
    try:
        frame, took, started, finished = sl.wait_spin_done(
            timeout=15, start_timeout=9, tap_y=2119)
    finally:
        sl.screenshot, sl.tap_at = old_shot, old_tap
    assert len(taps) == 1, f"кнопку колеса нажали {len(taps)} раз: {taps}"
    assert abs(taps[0][1] - 1960) < 30, taps
    assert started, "авто-тап не засчитан как старт спина"
    assert finished, "конец спина не распознан"
    print("ok: после авто-тапа колеса спин считается запущенным")


def test_timer_label_is_not_that_button():
    """Подпись таймера «Бесплатный приз можно поймать через …» — не кнопка."""
    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 44)
    d.text((60, 1900), "Бесплатный приз можно поймать через", font=f, fill=(230, 210, 255))
    marks = sl.bottom_marks(img)
    assert not marks["spin"], marks
    assert not (marks["detail"] and marks["spin"]), marks
    print("ok: подпись таймера не считается кнопкой «ПОЙМАТЬ»")


if __name__ == "__main__":
    test_bands()
    test_parse_label_tolerates_ocr_noise()
    test_prize_label_not_confused_with_button()
    test_position_does_not_matter()
    test_ticket_button_not_pressed()
    test_free_and_paid()
    test_attempts_over_screen()
    test_tile_exact_match()
    test_unreadable_price_keeps_button()
    test_prize_title_skips_chrome()
    test_prize_quality_gate()
    test_spin_end_needs_button_back()
    test_wait_spin_done_ignores_old_prize_screen()
    test_carrot_prize_ends_by_button_without_detail()
    test_prize_button_elsewhere_is_not_autotapped()
    test_bottom_marks_reads_button_via_narrow_band()
    test_autotap_wheel_button_after_prize_sheet()
    test_autotap_in_phase2_after_sheet_closes()
    test_autotap_counts_as_started()
    test_timer_label_is_not_that_button()
    print("все тесты прошли")
