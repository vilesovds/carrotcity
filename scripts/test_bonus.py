#!/usr/bin/env python3
"""Тесты модалки «ЕЖЕДНЕВНЫЕ МОРКОВКИ» — БЕЗ телефона.

Модалка рисуется на canvas (в a11y её нет), поэтому распознаём её OCR-ом,
а кнопку «ЗАБРАТЬ» ищем в нижней половине экрана.

    python3 scripts/test_bonus.py
"""

from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import carrotcity as cc  # noqa: E402

_FONT_CANDIDATES = (
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",              # Arch/Manjaro
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",  # Debian/Ubuntu
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",           # Fedora
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",     # macOS
)
FONT = next((p for p in _FONT_CANDIDATES if os.path.exists(p)), _FONT_CANDIDATES[0])
BG = (89, 27, 190)


def screen(title: str | None = "ЕЖЕДНЕВНЫЕ\nМОРКОВКИ", button: str | None = "ЗАБРАТЬ") -> Image.Image:
    img = Image.new("RGB", (1080, 2400), BG)
    d = ImageDraw.Draw(img)
    if title:
        d.text((80, 250), title, font=ImageFont.truetype(FONT, 92), fill=(255, 255, 255))
    if button:
        d.rectangle([36, 1680, 1044, 1810], fill=(255, 197, 36))
        f = ImageFont.truetype(FONT, 62)
        w = d.textlength(button, font=f)
        d.text(((1080 - w) / 2, 1705), button, font=f, fill=(40, 30, 10))
    return img


def test_modal_detected():
    assert cc.bonus_modal_on(screen()), "модалка не распознана"
    assert not cc.bonus_modal_on(Image.new("RGB", (1080, 2400), BG)), "пустой экран — не модалка"
    print("ok: модалка бонуса опознаётся по OCR")


def test_button_found_lower_half():
    """Кнопка «ЗАБРАТЬ» должна находиться в нижней половине (её там и ищем)."""
    import carrotcity_ocr as ocr

    img = screen()
    crop = img.crop((0, int(img.height * 0.45), img.width, img.height))
    lines = [l for l in ocr.ocr_best(crop, psm=6) if cc.flat_label(l.text).startswith("забрать")]
    assert lines, "кнопка «ЗАБРАТЬ» не найдена"
    assert lines[0].cy + int(img.height * 0.45) > 1500
    print("ok: кнопка «ЗАБРАТЬ» находится в нижней половине экрана")


def test_no_button_means_claimed():
    """Модалка без кнопки (уже забрано) — не считаем это ошибкой."""
    img = screen(button=None)
    assert cc.bonus_modal_on(img)
    print("ok: модалка без кнопки распознаётся как «уже забрано»")


if __name__ == "__main__":
    test_modal_detected()
    test_button_found_lower_half()
    test_no_button_means_claimed()
    print("все тесты прошли")
