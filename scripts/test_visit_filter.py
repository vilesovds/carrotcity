#!/usr/bin/env python3
"""Тесты фильтра карточек в scripts/visit_tasks.py — БЕЗ телефона.

Проверяем главное правило (баг 2 ноября): нельзя тапать задание, если это не
«Посетите раздел …». Работает на фейковом дереве a11y и фейковом экране.

    python3 scripts/test_visit_filter.py
"""

from __future__ import annotations

import importlib.util
import os
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from carrotcity import Node  # noqa: E402


def load():
    spec = importlib.util.spec_from_file_location("vt", os.path.join(HERE, "visit_tasks.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vt = load()


def node(text: str, y: int, h: int = 100, x1: int = 100, x2: int = 900, desc: str = "") -> Node:
    return Node(text=text, desc=desc, cls="TextView", clickable=False, enabled=True,
                x1=x1, y1=y, x2=x2, y2=y + h)


LIST_XML = "<x>ЗАДАНИЯ Активные Выполненные Архив</x>"
SHEET_XML = "<x>Условия выполнения задания</x>"


def list_screen(with_visit: bool = True) -> dict:
    nodes = [
        node("morkovka", 880, 72, 950, 1030),
        node("Добавьте любой товар в корзину", 900, 102),
    ]
    if with_visit:
        nodes += [
            node("morkovka", 1220, 72, 950, 1030),
            node("Посетите раздел «Чай и специи»", 1240, 120),
        ]
    return {"xml": LIST_XML, "nodes": nodes, "img": 10}


def sheet_screen(with_action: bool) -> dict:
    nodes = [node("Условия выполнения задания", 700, 60)]
    if with_action:
        nodes.append(node("ПОСЕТИТЬ РАЗДЕЛ", 2100, 93))
    return {"xml": SHEET_XML, "nodes": nodes, "img": 20}


def section_screen() -> dict:
    return {"xml": "<x>Искать в магазине Каталог</x>", "nodes": [], "img": 30}


class FakeUi:
    """Мини-замена carrotcity.Ui с записью тапов."""

    def __init__(self, screens, after_tap=None):
        self.screens = screens
        self.i = 0
        self.taps: list[tuple[int, int]] = []
        self.stale = False
        self.w, self.h = 1080, 2400
        self.after_tap = after_tap

    def cur(self) -> dict:
        return self.screens[min(self.i, len(self.screens) - 1)]

    @property
    def xml(self) -> str:
        return self.cur()["xml"]

    @property
    def nodes(self):
        return self.cur()["nodes"]

    @property
    def in_game(self) -> bool:
        return "задания" in self.xml.lower()

    def refresh(self, retries: int = 1):
        return self.xml

    def has(self, *keys: str) -> bool:
        low = self.xml.lower()
        return all(k.lower() in low for k in keys)

    def tap(self, x: int, y: int, wait: float = 0) -> None:
        self.taps.append((x, y))
        if self.after_tap:
            self.after_tap(self, x, y)

    def tap_node(self, n: Node, wait: float = 0) -> None:
        self.tap(*n.center)

    def back(self, wait: float = 0) -> None:
        self.i = min(self.i + 1, len(self.screens) - 1)

    def scroll_down(self, n: int = 1) -> None:
        pass

    def scroll_up(self, n: int = 1) -> None:
        pass

    def find_button(self, *keys: str, startswith: bool = False):
        cands = [n for n in self.nodes
                 if n.h > 60 and n.text.strip() and all(k.lower() in n.text.lower() for k in keys)]
        return max(cands, key=lambda n: n.h) if cands else None

    def find(self, *keys: str, **kw):
        for n in self.nodes:
            if all(k.lower() in n.label.lower() for k in keys):
                return n
        return None


class FakeGame:
    def __init__(self, ui):
        self.ui = ui


def patch_screenshot(ui: FakeUi):
    vt.screenshot = lambda: Image.new("RGB", (108, 240), (ui.cur()["img"],) * 3)


def test_classification():
    ui = FakeUi([list_screen()])
    ui.refresh()
    cards = vt.parse_cards(ui)
    assert len(cards) == 2, cards
    visits = [c for c in cards if c["visit"]]
    assert len(visits) == 1 and "Чай и специи" in visits[0]["title"], visits
    assert cards[0]["title"] == "Добавьте любой товар в корзину"
    print("ok: классификация карточек (visit vs «Добавьте любой товар»)")


def test_non_visit_never_tapped():
    """Главный регресс: карточка не-visit не должна тапаться вообще."""
    ui = FakeUi([list_screen()])
    patch_screenshot(ui)
    non_visit = [c for c in vt.parse_cards(ui) if not c["visit"]][0]
    res = vt.do_visit(FakeGame(ui), non_visit, apply=True)
    assert res == "not-visit", res
    assert ui.taps == [], f"были тапы: {ui.taps}"
    print("ok: не-visit карточка не тапается (0 тапов)")


def test_sheet_without_action_is_skipped():
    """Если в листе нет «ПОСЕТИТЬ РАЗДЕЛ» — жёлтую кнопку не жмём, выходим."""
    ui = FakeUi([list_screen(), sheet_screen(with_action=False)])
    patch_screenshot(ui)
    ui.after_tap = lambda u, x, y: setattr(u, "i", 1)      # тап по карточке → лист
    visit = [c for c in vt.parse_cards(ui) if c["visit"]][0]
    res = vt.do_visit(FakeGame(ui), visit, apply=True)
    assert res == "not-visit", res
    assert len(ui.taps) == 1, f"должен быть только тап по карточке: {ui.taps}"
    print("ok: лист без «ПОСЕТИТЬ РАЗДЕЛ» → назад, жёлтая кнопка не нажата")


def test_visit_flow_completes():
    """Полный путь: карточка → лист → кнопка → раздел → назад → задание исчезло."""
    screens = [list_screen(), sheet_screen(with_action=True), section_screen(),
               list_screen(with_visit=False)]

    def after_tap(u, x, y):
        u.i = {0: 1, 1: 2}.get(u.i, u.i + 1)

    ui = FakeUi(screens, after_tap=after_tap)
    patch_screenshot(ui)
    visit = [c for c in vt.parse_cards(ui) if c["visit"]][0]
    res = vt.do_visit(FakeGame(ui), visit, apply=True)
    assert res == "done", res
    assert any(y == 2146 for _, y in ui.taps), f"кнопка «ПОСЕТИТЬ РАЗДЕЛ» не нажата: {ui.taps}"
    print("ok: полный путь задания (карточка → раздел → задание ушло из «Активных»)")


def test_dry_run_no_taps():
    ui = FakeUi([list_screen()])
    patch_screenshot(ui)
    visit = [c for c in vt.parse_cards(ui) if c["visit"]][0]
    res = vt.do_visit(FakeGame(ui), visit, apply=False)
    assert res == "skipped" and ui.taps == [], (res, ui.taps)
    print("ok: dry-run ничего не тапает")


if __name__ == "__main__":
    test_classification()
    test_non_visit_never_tapped()
    test_sheet_without_action_is_skipped()
    test_visit_flow_completes()
    test_dry_run_no_taps()
    print("все тесты прошли")
