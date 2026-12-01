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


def sheet_screen(with_action: bool, action_text: str = "ПОСЕТИТЬ РАЗДЕЛ") -> dict:
    nodes = [node("Условия выполнения задания", 700, 60)]
    if with_action:
        nodes.append(node(action_text, 2100, 93))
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

    def dump_once(self) -> bool:
        self.stale = False
        return True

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


def patch_ocr(ui: FakeUi):
    """Фейковый OCR: карточки «читаем» из того же дерева, что и a11y.

    В жизни после прокрутки дерево устаревает и скрипт идёт по OCR —
    в тесте пикселей нет, поэтому подменяем ocr_cards/screen_is_tasks.
    """
    class Shim:
        def __init__(self, nodes):
            self.nodes = nodes

    old = (vt.ocr_cards, vt.screen_is_tasks, vt.ocr_list)
    vt.ocr_cards = lambda _img: [dict(c, src="ocr") for c in vt.parse_cards(Shim(ui.nodes))]
    vt.screen_is_tasks = lambda _img: True
    vt.ocr_list = lambda _img: (True, [dict(c, src="ocr") for c in vt.parse_cards(Shim(ui.nodes))])

    def restore():
        vt.ocr_cards, vt.screen_is_tasks, vt.ocr_list = old
    return restore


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


def test_page_visit_flow_completes():
    """«Посетите страницу с товаром»: в листе кнопка «ПОСЕТИТЬ СТРАНИЦУ».

    Такой лист приходит для задания от Захара (9 ноября): кнопка называется
    иначе, и старый фильтр по «ПОСЕТИТЬ РАЗДЕЛ» считал его не-visit.
    """
    screens = [list_screen(),
               sheet_screen(with_action=True, action_text="ПОСЕТИТЬ СТРАНИЦУ"),
               section_screen(), list_screen(with_visit=False)]

    def after_tap(u, x, y):
        u.i = {0: 1, 1: 2}.get(u.i, u.i + 1)

    ui = FakeUi(screens, after_tap=after_tap)
    patch_screenshot(ui)
    visit = [c for c in vt.parse_cards(ui) if c["visit"]][0]
    res = vt.do_visit(FakeGame(ui), visit, apply=True)
    assert res == "done", res
    assert any(y == 2146 for _, y in ui.taps), f"кнопка «ПОСЕТИТЬ СТРАНИЦУ» не нажата: {ui.taps}"
    print("ok: задание «Посетите страницу с товаром» выполняется (кнопка «ПОСЕТИТЬ СТРАНИЦУ»)")


def test_sheet_action_ignores_heading():
    """Кнопка листа — внизу, а не заголовок «Посетите страницу с товаром…».

    9 ноября sheet_action читал весь экран и возвращал заголовок (y≈1014):
    тап уходил в текст, задание не выполнялось.
    """
    import carrotcity_ocr
    from carrotcity_ocr import OcrLine

    ui = FakeUi([sheet_screen(with_action=False)])
    ui.cur()["nodes"] = []                 # a11y пуст → идём OCR-ом
    patch_screenshot(ui)

    def fake_ocr(img, psm=6, **kw):
        return [
            # заголовок листа — длинный, должен отсечься
            OcrLine("ПОСЕТИТЬ СТРАНИЦУ С ТОВАРОМ ОТ ЗАХАРА", 90.0, 40, 5, 340, 45),
            # настоящая кнопка внизу
            OcrLine("ПОСЕТИТЬ СТРАНИЦУ", 90.0, 60, 30, 300, 75),
        ]

    orig = carrotcity_ocr.ocr_best
    carrotcity_ocr.ocr_best = fake_ocr
    try:
        action = vt.sheet_action(FakeGame(ui), tries=1)
    finally:
        carrotcity_ocr.ocr_best = orig
    assert action is not None, "кнопка не найдена"
    assert action["text"] == "ПОСЕТИТЬ СТРАНИЦУ", action
    print("ok: sheet_action берёт кнопку «ПОСЕТИТЬ СТРАНИЦУ», а не заголовок")


def test_dry_run_no_taps():
    ui = FakeUi([list_screen()])
    patch_screenshot(ui)
    visit = [c for c in vt.parse_cards(ui) if c["visit"]][0]
    res = vt.do_visit(FakeGame(ui), visit, apply=False)
    assert res == "skipped" and ui.taps == [], (res, ui.taps)
    print("ok: dry-run ничего не тапает")


class ScrollingUi(FakeUi):
    """Фейк с реальной прокруткой: back() возвращает к началу списка,
    scroll_down() листает к следующему экрану списка."""

    def back(self, wait: float = 0) -> None:
        self.i = 0

    def scroll_down(self, n: int = 1) -> None:
        self.i = min(self.i + n, len(self.screens) - 1)

    def scroll_up(self, n: int = 1) -> None:
        self.i = max(self.i - n, 0)


VISIT_FULL = "Посетите раздел с ароматическими свечами диффузорами"
VISIT_CUT = "Посетите раздел с ароматическими свечами…"


def two_screen_list() -> list[dict]:
    """Экран 1 — только не-visit карточка, экран 2 — нужное задание."""
    return [
        {"xml": LIST_XML,
         "nodes": [node("morkovka", 880, 72, 950, 1030),
                   node("Добавьте любой товар в корзину", 900, 102)],
         "img": 10},
        {"xml": LIST_XML,
         "nodes": [node("morkovka", 1220, 72, 950, 1030),
                   node(VISIT_FULL, 1240, 120)],
         "img": 11},
    ]


def test_same_card_truncated():
    assert vt.same_card(VISIT_CUT, VISIT_FULL), "обрезанный заголовок не совпал"
    assert not vt.same_card("Добавьте любой товар в корзину", VISIT_FULL)
    assert not vt.same_card("Посетите раздел с книгами", VISIT_FULL)
    assert not vt.same_card("Посетите", VISIT_FULL)
    print("ok: обрезанный заголовок карточки сопоставляется с полным")


def test_next_visit_scrolls_to_card():
    """Карточка «Посетите» со второго экрана списка находится прокруткой."""
    ui = ScrollingUi(two_screen_list())
    patch_screenshot(ui)
    restore = patch_ocr(ui)
    try:
        hit = vt.next_visit_card(FakeGame(ui), [])
    finally:
        restore()
    assert hit is not None, "карточка не найдена прокруткой"
    assert vt.is_visit(hit["title"]), hit
    assert hit["y"] == 1240 + 60, hit
    print("ok: первая visit-карточка ищется прокруткой и читается в свежем кадре")


def test_next_visit_skips_tried():
    ui = ScrollingUi(two_screen_list())
    patch_screenshot(ui)
    restore = patch_ocr(ui)
    try:
        assert vt.next_visit_card(FakeGame(ui), [VISIT_FULL]) is None, "обработанная карточка не пропущена"
    finally:
        restore()
    print("ok: уже обработанные карточки пропускаются")


def test_next_visit_absent_returns_none():
    ui = ScrollingUi(two_screen_list()[:1])       # visit-карточки нет вообще
    patch_screenshot(ui)
    restore = patch_ocr(ui)
    try:
        assert vt.next_visit_card(FakeGame(ui), []) is None
    finally:
        restore()
    print("ok: если карточек «Посетите» нет — None, без тапов")


def test_do_visit_after_scroll():
    """Регресс 3 ноября: карточка со второго экрана списка должна тапаться."""
    screens = two_screen_list() + [sheet_screen(with_action=True), section_screen(),
                                   two_screen_list()[:1]]
    ui = ScrollingUi(screens)
    patch_screenshot(ui)

    def after_tap(u, x, y):
        if y == 1300:              # тап по карточке
            u.i = 2
        elif y == 2146:            # кнопка «ПОСЕТИТЬ РАЗДЕЛ»
            u.i = 3
        u.scroll_down = lambda n=1: None

    ui.after_tap = after_tap
    patch_screenshot(ui)
    restore = patch_ocr(ui)
    try:
        card = vt.next_visit_card(FakeGame(ui), [])
    finally:
        restore()
    assert card is not None and card["y"] == 1300, card
    res = vt.do_visit(FakeGame(ui), card, apply=True)
    assert res == "done", res
    assert (540, 1300) in ui.taps, ui.taps
    assert any(t[1] == 2146 for t in ui.taps), ui.taps
    print("ok: задание со второго экрана списка выполнено полностью")


# --- OCR-фолбэк: список читается зрением, когда a11y пуст (3 ноября) --------

_FONT_CANDIDATES = (
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",              # Arch/Manjaro
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",  # Debian/Ubuntu
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",           # Fedora
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",     # macOS
)
FONT = next((p for p in _FONT_CANDIDATES if os.path.exists(p)), _FONT_CANDIDATES[0])
TASKS = [
    ("Посетите раздел с книгами для детей", "5", "23:36:19"),
    ("Купите одежду и носки бренда Omsa", "7 500", "23:36:19"),
    ("Посетите раздел с канцтоварами", "5", "23:36:19"),
]


def tasks_image(rows=TASKS) -> Image.Image:
    """Экран списка заданий: шапка с табами + карточки (иконка, заголовок, награда)."""
    from PIL import ImageDraw, ImageFont

    img = Image.new("RGB", (1080, 2400), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_head = ImageFont.truetype(FONT, 60)
    f_title = ImageFont.truetype(FONT, 46)
    f_small = ImageFont.truetype(FONT, 40)
    d.text((400, 600), "ЗАДАНИЯ", font=f_head, fill=(20, 20, 20))
    for i, tab in enumerate(("Активные", "Выполненные", "Архив")):
        d.text((60 + i * 330, 720), tab, font=f_small, fill=(20, 20, 20))
    y = 900
    for title, reward, timer in rows:
        d.rectangle([60, y - 60, 160, y + 60], fill=(60, 90, 200))
        d.text((190, y - 25), title, font=f_title, fill=(15, 15, 15))
        d.text((900, y - 25), reward, font=f_small, fill=(15, 15, 15))
        d.text((190, y + 60), timer, font=f_small, fill=(120, 120, 120))
        y += 294
    return img


class SilentUi(FakeUi):
    """a11y отдаёт только шапку — содержимого списка в дереве нет."""

    def __init__(self, img, screens=1):
        super().__init__([{"xml": "<x>Морковск Home Перейти вверх</x>", "nodes": [], "img": 0}] * screens)
        self.img = img

    def refresh(self, retries: int = 1):
        return self.xml

    def dump_once(self) -> bool:
        self.stale = False
        return True


def test_ocr_screen_is_tasks():
    vt.ocr_available = lambda: True
    assert vt.screen_is_tasks(tasks_image()), "список не распознан по OCR"
    empty = Image.new("RGB", (1080, 2400), (255, 255, 255))
    assert not vt.screen_is_tasks(empty)
    print("ok: экран списка опознаётся по OCR, пустой экран — нет")


def test_ocr_cards():
    cards = vt.ocr_cards(tasks_image())
    titles = [c["title"] for c in cards]
    assert len(cards) == 3, titles
    visits = [c for c in cards if c["visit"]]
    assert len(visits) == 2, titles
    assert all(c["src"] == "ocr" for c in cards)
    assert 850 < cards[0]["y"] < 1000, cards[0]
    print("ok: карточки и их координаты читаются по OCR, «Посетите» отделены")


def test_ocr_cards_do_not_take_second_line():
    """Вторая строка заголовка и таймер не должны становиться карточками."""
    titles = [c["title"] for c in vt.ocr_cards(tasks_image())]
    assert not any("23:36" in t for t in titles), titles
    print("ok: таймеры и прочий текст не считаются карточками")


def test_list_cards_falls_back_to_ocr():
    img = tasks_image()
    ui = SilentUi(img)
    vt.screenshot = lambda: img
    cards, src = vt.list_cards(FakeGame(ui))
    assert src == "ocr" and len(cards) == 3, (src, cards)
    print("ok: пустой a11y → карточки читаются OCR-ом")


def bonus_card_image(top: int = 860) -> Image.Image:
    """Карточка «Заходите в Морковск …» с синей кнопкой «ЗАБРАТЬ» справа.

    `top` — верх карточки: 22 ноября она уехала наверх (заголовок на y≈780).
    """
    from PIL import ImageDraw, ImageFont

    img = Image.new("RGB", (1080, 2400), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle([40, top, 1040, top + 370], fill=(255, 210, 80))       # карточка
    f = ImageFont.truetype(FONT, 48)
    d.text((170, top + 30), "Заходите в Морковск", font=f, fill=(30, 30, 30))
    d.text((170, top + 85), "каждый день и забирайте морковки", font=f, fill=(30, 30, 30))
    d.rectangle([738, top + 35, 1014, top + 155], fill=(16, 0, 128))   # кнопка
    fbtn = ImageFont.truetype(FONT, 46)
    w = d.textlength("ЗАБРАТЬ", font=fbtn)
    d.text((738 + (276 - w) / 2, top + 55), "ЗАБРАТЬ", font=fbtn, fill=(255, 255, 255))
    return img


def test_bonus_card_button_found():
    """Кнопка «ЗАБРАТЬ» находится при любом положении карточки.

    22 ноября карточка уехала вверх (заголовок y≈780), а поиск был жёстко
    в полосе 820…1350 — бонус не забирался три дня.
    """
    for top in (700, 860, 1000):
        btn = vt._bonus_card_button(bonus_card_image(top))
        assert btn, f"кнопка не найдена при top={top}"
        assert 700 < btn["x"] < 1060, (top, btn)
        assert top < btn["y"] < top + 220, (top, btn)
    empty = Image.new("RGB", (1080, 2400), (255, 255, 255))
    assert vt._bonus_card_button(empty) is None, "на пустом экране кнопки быть не должно"
    print("ok: кнопка «ЗАБРАТЬ» находится при любом положении карточки бонуса")


def two_line_tasks_image() -> Image.Image:
    """Две карточки с ОДИНАКОВОЙ первой строкой заголовка (скриншот 15 ноября).

    Вёрстка переносит длинный заголовок на вторую строку: «Посетите раздел
    с товарами» + «для красивой улыбки». Пока вторая строка терялась, обе
    карточки имели один заголовок и вторая считалась «уже сделанной».
    """
    from PIL import ImageDraw, ImageFont

    img = Image.new("RGB", (1080, 2400), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_head = ImageFont.truetype(FONT, 60)
    f_title = ImageFont.truetype(FONT, 46)
    f_small = ImageFont.truetype(FONT, 40)
    d.text((400, 600), "ЗАДАНИЯ", font=f_head, fill=(20, 20, 20))
    for i, tab in enumerate(("Активные", "Выполненные", "Архив")):
        d.text((60 + i * 330, 720), tab, font=f_small, fill=(20, 20, 20))
    rows = (("товарами", "для красивой улыбки"),
            ("товарами", "для ухода за волосами"),
            ("бытовой химией", ""))
    y = 1000
    for tail, second in rows:
        d.rectangle([60, y - 60, 160, y + 40], fill=(60, 90, 200))       # иконка
        d.text((190, y - 25), f"Посетите раздел с {tail}", font=f_title, fill=(15, 15, 15))
        d.text((900, y - 25), "5", font=f_small, fill=(15, 15, 15))      # награда
        if second:
            d.text((190, y + 45), second, font=f_title, fill=(15, 15, 15))
        d.text((190, y + 130), "05:20:12", font=f_small, fill=(120, 120, 120))
        y += 294
    return img


def test_card_title_takes_second_line():
    """Вторая строка заголовка склеивается с первой (баг 15 ноября).

    «Посетите раздел с товарами» + «для красивой улыбки» — это ОДНА карточка,
    и без второй строки две разные карточки становились неотличимы.
    """
    cards = vt.ocr_cards(two_line_tasks_image())
    titles = [c["title"] for c in cards]
    assert len(cards) == 3, titles
    assert "для красивой улыбки" in titles[0], titles
    assert "для ухода за волосами" in titles[1], titles
    assert "05:20" not in " ".join(titles), titles      # таймер не приклеился
    assert all(c["visit"] for c in cards), titles
    print("ok: вторая строка заголовка склеивается, карточки различимы")


def test_same_first_line_cards_both_processed():
    """Нельзя пропустить вторую карточку с тем же началом заголовка."""
    cards = vt.ocr_cards(two_line_tasks_image())
    first, second = cards[0], cards[1]
    tried = [{"title": first["title"], "y": first["y"]}]
    assert not vt._was_tried(second, tried), "вторая карточка считается уже сделанной"
    assert vt._was_tried(dict(first, y=first["y"] + 40), tried), "та же карточка не узнана"
    print("ok: карточки с одинаковым началом заголовка не схлопываются в одну")


def test_clean_title_strips_icon_garbage():
    """Иконка карточки даёт мусорные БУКВЫ перед заголовком (баг 5 ноября).

    «@Ш> Посетите …»: старый clean_title срезал только не-буквы, «Ш>»
    оставалось, проверка глагола не проходила — задания не находились.
    """
    cases = (("@Ш> Посетите раздел с товарами 5 é", "посетите раздел с товарами"),
             ("Га Посетите раздел с бытовой 5 é", "посетите раздел с бытовой"),
             ("ВА Купите любые витамины 7500 й", "купите любые витамины"))
    for raw, want in cases:
        got = vt.flat(vt.clean_title(raw))
        assert got.startswith(want), (raw, got)
        assert vt.TITLE_VERBS.match(got), raw
    print("ok: мусор от иконки («@Ш> », «Га ») срезается, заголовок распознаётся")


if __name__ == "__main__":
    test_classification()
    test_non_visit_never_tapped()
    test_sheet_without_action_is_skipped()
    test_visit_flow_completes()
    test_page_visit_flow_completes()
    test_sheet_action_ignores_heading()
    test_dry_run_no_taps()
    test_same_card_truncated()
    test_next_visit_scrolls_to_card()
    test_next_visit_skips_tried()
    test_next_visit_absent_returns_none()
    test_do_visit_after_scroll()
    test_ocr_screen_is_tasks()
    test_ocr_cards()
    test_ocr_cards_do_not_take_second_line()
    test_list_cards_falls_back_to_ocr()
    test_bonus_card_button_found()
    test_clean_title_strips_icon_garbage()
    test_card_title_takes_second_line()
    test_same_first_line_cards_both_processed()
    print("все тесты прошли")
