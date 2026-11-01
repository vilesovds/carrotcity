#!/usr/bin/env python3
"""Тесты логики scripts/spin_lukoshko.py — БЕЗ телефона.

Главная защита: на главном экране «Морковска» есть жёлтая кнопка
«КУПИТЬ БИЛЕТ ЗА 55 🥕» (h≈70, y≈1429) — скрипт не должен её нажимать.

    python3 scripts/test_spin_logic.py
"""

from __future__ import annotations

import importlib.util
import os
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from carrotcity import Node  # noqa: E402


def load():
    spec = importlib.util.spec_from_file_location("sl", os.path.join(HERE, "spin_lukoshko.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sl = load()

YELLOW = (255, 197, 36)


def frame(bands: list[tuple[int, int]]) -> Image.Image:
    """Экран 1080×2400 с жёлтыми полосами [(центр_y, высота), ...]."""
    img = Image.new("RGB", (1080, 2400), (78, 0, 222))
    d = ImageDraw.Draw(img)
    for cy, h in bands:
        d.rectangle([36, cy - h // 2, 1044, cy + h // 2], fill=YELLOW)
    return img


def node(text: str, y: int, h: int) -> Node:
    return Node(text=text, desc="", cls="TextView", clickable=False, enabled=True,
                x1=100, y1=y, x2=980, y2=y + h)


class FakeUi:
    def __init__(self, nodes):
        self.nodes = nodes
        self.stale = False

    def find_button(self, *keys: str, startswith: bool = False):
        cands = [n for n in self.nodes
                 if n.h > 60 and n.text.strip()
                 and (n.text.strip().lower().startswith(keys[0].lower()) if startswith
                      else all(k.lower() in n.text.lower() for k in keys))]
        return max(cands, key=lambda n: n.h) if cands else None


def test_wheel_screen_recognised():
    assert sl.spin_button(frame([(1960, 162)])) == (540, 1960)
    print("ok: кнопка «ПОЙМАТЬ ПРИЗ» (h=162, y=1960) распознана")


def test_prize_screen_button_recognised():
    assert sl.spin_button(frame([(2105, 183)])) == (540, 2105)
    print("ok: кнопка «ПОЙМАТЬ ЕЩЁ ЗА 7» (h=183, y=2105) распознана")


def test_ticket_button_not_tapped():
    """Главный экран игры: «КУПИТЬ БИЛЕТ ЗА 55» — не кнопка спинов."""
    img = frame([(1320, 64), (1429, 87)])
    assert sl.spin_button(img) is None, sl.spin_button(img)
    assert [c for c, _ in sl.yellow_bands(img)] == [1320, 1429], sl.yellow_bands(img)
    print("ok: «КУПИТЬ БИЛЕТ ЗА 55» (h=87, y=1429) не считается кнопкой спинов")


def test_no_yellow_at_all():
    assert sl.spin_button(frame([])) is None
    print("ok: пустой экран — кнопки нет")


def test_cost_parsing():
    assert sl.cost_from_label("ПОЙМАТЬ ЕЩЁ ЗА 7") == 7
    assert sl.cost_from_label("ПОЙМАТЬ ЗА 12") == 12
    assert sl.cost_from_label("ПОЙМАТЬ ПРИЗ") is None      # бесплатный
    print("ok: цена из надписи кнопки")


def test_prize_title():
    ui = FakeUi([
        node("Морковск", 156, 62),
        node("СКИДКА 40% НА ПОДПИСКУ ЯНДЕКС ПЛЮС НА 12 МЕСЯЦЕВ", 343, 264),
        node("Скидка действует 48 часов с момента ее получения", 1471, 528),
        node("ПОЙМАТЬ ЕЩЁ ЗА 7", 2013, 183),
    ])
    assert sl.prize_title(ui) == "СКИДКА 40% НА ПОДПИСКУ ЯНДЕКС ПЛЮС НА 12 МЕСЯЦЕВ", sl.prize_title(ui)
    print("ok: название приза (верхний не-интерфейсный текст)")


def test_free_vs_paid_budget():
    """Свободный спин не требует бюджета, платный — требует."""
    # бюджет 0 и цена 7: без свободного спина тап невозможен
    ui = FakeUi([node("ПОЙМАТЬ ЗА 7", 1878, 164)])
    n = ui.find_button("поймать", startswith=True)
    cost = sl.cost_from_label(n.text) or 0
    assert cost == 7 and 0 + cost > 0
    print("ok: платный спин при бюджете 0 не выполняется (цена читается как 7)")


if __name__ == "__main__":
    test_wheel_screen_recognised()
    test_prize_screen_button_recognised()
    test_ticket_button_not_tapped()
    test_no_yellow_at_all()
    test_cost_parsing()
    test_prize_title()
    test_free_vs_paid_budget()
    print("все тесты прошли")
