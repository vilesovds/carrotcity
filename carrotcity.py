#!/usr/bin/env python3
"""
carrotcity — автоматизация игры «Морковск» в приложении Ozon (Android, adb).

Здесь живёт библиотека (adb, скриншоты, a11y, навигация, баланс) и короткий CLI
поверх актуальных сценариев из scripts/:

  status  — что на экране, баланс морковок
  nav     — довести приложение до экрана «Лукошко с призами»
  tasks   — задания «Посетите раздел …»   (scripts/visit_tasks.py)
  spin    — крутить «Лукошко»             (scripts/spin_lukoshko.py)
  all     — полный прогон                 (scripts/daily.py)

Требования: adb в PATH, телефон по USB с включённой отладкой, tesseract +
локальные модели OCR (scripts/fetch_ocr_models.sh), пакеты из requirements.txt.
Подробности, карта интерфейса и все грабли — в AGENTS.md.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

APP_PACKAGE = "ru.ozon.app.android"
APP_ACTIVITY = f"{APP_PACKAGE}/.ui.start.AppHostActivity"
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")

# --- adb --------------------------------------------------------------------


# Таймауты на один вызов adb. Без них зависший `uiautomator dump` (бывает
# «could not get idle state» минутами) блокирует скрипт навсегда — ловили
# 4 ноября, когда прогон «зациклился» на 15 минут.
AT_DUMP = 15        # uiautomator dump: нормальный ответ 2–3 с
AT_CAP = 12         # screencap
AT_INPUT = 15       # input tap/swipe/keyevent
AT_DEFAULT = 30
_ADB_MISSING = False      # уже пожаловались на отсутствие adb?


def adb(*args: str, binary: bool = False, timeout: int | None = None):
    if timeout is None:
        if args[:2] == ("shell", "uiautomator"):
            timeout = AT_DUMP
        elif args[:1] == ("exec-out",):
            timeout = AT_CAP
        elif args[:2] == ("shell", "input"):
            timeout = AT_INPUT
        else:
            timeout = AT_DEFAULT
    cmd = ["adb", *args]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return b"" if binary else ""            # вызывающий код увидит пустоту
    except OSError:
        # adb не установлен или не в PATH: библиотека должна импортироваться и
        # работать в тестах без телефона (на этом падал CI 1 декабря).
        global _ADB_MISSING
        if not _ADB_MISSING:
            _ADB_MISSING = True
            print("• adb не найден в PATH — работаю без телефона", flush=True)
        return b"" if binary else ""
    if binary:
        return res.stdout
    return res.stdout.decode("utf-8", "replace")


def devices() -> list[str]:
    out = adb("devices")
    return [l.split()[0] for l in out.splitlines()[1:] if l.strip().endswith("device")]


def screen_size() -> tuple[int, int]:
    out = adb("shell", "wm", "size")
    m = re.search(r"(\d+)x(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)


class Node:
    __slots__ = ("text", "desc", "cls", "clickable", "enabled", "x1", "y1", "x2", "y2")

    def __init__(self, text, desc, cls, clickable, enabled, x1, y1, x2, y2):
        self.text = text
        self.desc = desc
        self.cls = cls
        self.clickable = clickable
        self.enabled = enabled
        self.x1, self.y1, self.x2, self.y2 = x1, y1, x2, y2

    @property
    def h(self) -> int:
        return self.y2 - self.y1

    @property
    def w(self) -> int:
        return self.x2 - self.x1

    @property
    def center(self) -> tuple[int, int]:
        return (self.x1 + self.x2) // 2, (self.y1 + self.y2) // 2

    @property
    def label(self) -> str:
        """Текст или content-desc — в Ozon подписи вкладок лежат в content-desc."""
        return (self.text + " " + self.desc).strip()

    @property
    def visible(self) -> bool:
        # в дереве a11y встречаются «схлопнутые» дубли с нулевой высотой
        return self.h > 12 and self.w > 12

    def __repr__(self) -> str:
        return f"<{self.cls} {self.text[:28]!r} [{self.x1},{self.y1}][{self.x2},{self.y2}]>"


class Ui:
    """Доступ к дереву доступности экрана."""

    WHEEL_MARKER = "left-hand"  # элементы колеса Лукошка, пока оно крутится

    # признаки экрана «Морковск» (заголовок игры — картинка, текста «Морковск» нет)
    GAME_MARKERS = ("лукошко", "задания", "морковки за покупки", "купить билет", "джекпот")

    def __init__(self):
        self.w, self.h = screen_size()
        self._xml = ""
        self._nodes: list[Node] = []
        self.stale = False
        self._waket_at = 0.0

    # -- базовые действия --
    def tap(self, x: int, y: int, wait: float = 1.5) -> None:
        # Тап в системную полосу (статус-бар) раскрывает «шторку», а в нижнюю
        # зону жестов — уводит на рабочий стол. Всегда держимся внутри экрана.
        x = max(20, min(int(x), self.w - 20))
        y = max(TOP_SAFE, min(int(y), self.h - BOTTOM_SAFE))
        adb("shell", "input", "tap", str(x), str(y))
        time.sleep(wait)

    def tap_node(self, node: Node, wait: float = 1.5) -> None:
        self.tap(*node.center, wait=wait)

    def tap_text(self, *keys: str, clickable: bool | None = None, wait: float = 2.0) -> bool:
        node = self.find(*keys, clickable=clickable)
        if not node:
            return False
        self.tap_node(node, wait=wait)
        return True

    def swipe(self, x1, y1, x2, y2, ms: int = 300) -> None:
        adb("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms))
        time.sleep(0.5)

    def shade_open(self) -> bool:
        """Открыта «шторка» (панель уведомлений) — она перекрывает приложение."""
        return "NotificationShade" in self.focus_window()

    def close_shade(self) -> bool:
        """Свернуть шторку. Возвращает True, если она была открыта.

        Шторку ловили 7–9 ноября: свайп/тап у верхней кромки (в т.ч. от
        системы поверх нашего жеста) раскрывал панель, а скрипт продолжал
        работать «в пустоту». BACK со шторки иногда уводит на лаунчер,
        поэтому сворачиваем командой.
        """
        if not self.shade_open():
            return False
        adb("shell", "cmd", "statusbar", "collapse", timeout=8)
        time.sleep(1.0)
        return True

    # Жест прокрутки всегда внутри «безопасной» полосы: старт не выше
    # SCROLL_TOP и не ниже SCROLL_BOTTOM. Свайп, начатый у верхней кромки
    # экрана, Android превращает в раскрытие «шторки» уведомлений (ловили
    # на живых прогонах), а у нижней — в системный жест «домой».
    # Геометрия подобрана экспериментально (10 ноября): свайп вниз, который
    # доходит до 0.86 H и делается медленно (600 мс), ColorOS принимает за
    # жест «открыть шторку» — проверено 5/6 и 10/10. С полосой 0.52…0.81 и
    # длительностью ~250 мс шторка не открывалась ни разу (0/10).
    SCROLL_TOP = 0.52
    SCROLL_BOTTOM = 0.81
    SCROLL_MS = 250

    def scroll_down(self, n: int = 1) -> None:
        for _ in range(n):
            # палец вверх — шторка от такого жеста не открывается
            self.swipe(self.w // 2, int(self.h * self.SCROLL_BOTTOM),
                       self.w // 2, int(self.h * self.SCROLL_TOP), ms=self.SCROLL_MS)

    def scroll_up(self, n: int = 1) -> None:
        for _ in range(n):
            # Старт ниже середины: свайп вниз, начатый высоко, Android
            # принимает за жест «открыть шторку» (10 ноября пользователь
            # видел, как панель реально опускается).
            self.swipe(self.w // 2, int(self.h * self.SCROLL_TOP),
                       self.w // 2, int(self.h * self.SCROLL_BOTTOM), ms=self.SCROLL_MS)
            self.close_shade()

    def back(self, wait: float = 2.0) -> None:
        adb("shell", "input", "keyevent", "KEYCODE_BACK")
        time.sleep(wait)

    # -- состояние экрана --
    def refresh(self, retries: int = 4) -> str:
        """Обновить дерево a11y.

        Важно: на экране игры постоянно тикает таймер, из-за этого
        `uiautomator dump` часто падает с `ERROR: could not get idle state`,
        а файл /sdcard/ui.xml остаётся от ПРОШЛОГО экрана. Поэтому дамп
        пересоздаём (rm + dump), проверяем результат и только потом парсим.

        Один дамп стоит ~2.5 с, поэтому в горячих путях (лист задания, экран
        приза) вызывайте `dump_once()` или вообще обходитесь OCR.
        """
        self.stale = True
        for i in range(retries):
            adb("shell", "rm", "-f", "/sdcard/ui.xml")
            out = adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
            if not out or "could not get idle" in out or "ERROR" in out:
                time.sleep(1.0 + 0.5 * i)
                continue
            xml = adb("shell", "cat", "/sdcard/ui.xml")
            if not xml.lstrip().startswith("<?xml"):
                time.sleep(1.0 + 0.5 * i)
                continue
            self._xml = xml
            self._nodes = self._parse(xml)
            self.stale = False
            return xml
        return self._xml

    def dump_once(self) -> bool:
        """Один быстрый дамп без повторов. True — дерево свежее."""
        return self.refresh(retries=1) is not None and not self.stale

    @property
    def xml(self) -> str:
        return self._xml

    @property
    def nodes(self) -> list[Node]:
        return self._nodes

    @staticmethod
    def _parse(xml: str) -> list[Node]:
        out: list[Node] = []
        for m in re.finditer(r"<node[^>]*>", xml):
            tag = m.group(0)

            def attr(name: str) -> str:
                hit = re.search(name + r'="([^"]*)"', tag)
                return hit.group(1) if hit else ""

            nums = re.findall(r"-?\d+", attr("bounds"))
            if len(nums) != 4:
                continue
            out.append(
                Node(
                    text=attr("text"),
                    desc=attr("content-desc"),
                    cls=attr("class").split(".")[-1],
                    clickable=attr("clickable") == "true",
                    enabled=attr("enabled") == "true",
                    x1=int(nums[0]),
                    y1=int(nums[1]),
                    x2=int(nums[2]),
                    y2=int(nums[3]),
                )
            )
        return out

    @property
    def in_game(self) -> bool:
        """Экран игры «Морковск» (не путать с профилем Ozon).

        Раньше здесь хватало любого из маркеров, и профиль Ozon попадал в
        «игру» из-за рекламной карточки «Джекпот 30 млн ₽» — из-за этого
        навигация ходила между профилем и главной по кругу (3 ноября).
        Теперь признак один: заголовок «Морковск» в шапке игры либо плитки
        разделов на главной.
        """
        if self.on_game_home:
            return True
        return any(flat_label(n.text or n.desc) == flat_label(MORKOVSK_TITLE) for n in self._nodes)

    # «ФОРТУНАТА» — второй барабан (билеты «Джекпот»). Сверху у неё тоже
    # написано «Морковск», жёлтая кнопка «КУПИТЬ БИЛЕТ ЗА 55» попадает под
    # правило «главный экран игры», а плиток «Лукошко/Задания» нет вообще.
    # Проверено 3 ноября: BACK с неё возвращает на главный экран «Морковска».
    FORTUNATA_MARKERS = ("фортуната", "ваши билеты")

    @property
    def on_fortunata(self) -> bool:
        """Экран «ФОРТУНАТА» (второй барабан, билеты Джекпота).

        Сначала проверяем главную: на ней тоже есть «КУПИТЬ БИЛЕТ ЗА 55» и
        «Как играть», из-за чего первые маркеры давали ложное срабатывание
        (3 ноября навигация не могла уйти с «Фортунаты», которой не было).
        """
        if self.on_game_home:
            return False
        low = self._xml.lower()
        return any(m in low for m in self.FORTUNATA_MARKERS)

    # Плитки разделов — только на главном экране игры. На подстраницах
    # («ФОРТУНАТА», «ВАШИ МОРКОВКИ», список заданий) их нет, зато сверху
    # всегда есть «Морковск» — тап по нему ведёт на главную (проверено 3 ноября).
    GAME_TILES = ("лукошко", "задания", "розыгрыши", "итоги")

    @property
    def on_game_home(self) -> bool:
        labels = {flat_label(n.text or n.desc) for n in self._nodes}
        return sum(1 for t in self.GAME_TILES if t in labels) >= 3

    @property
    def game_title_node(self):
        """«Морковск» в шапке игры — ссылка на главную страницу."""
        for n in self._nodes:
            if flat_label(n.text or n.desc) == MORKOVSK_TITLE.lower() and n.center[1] < 320:
                return n
        return None

    GAME_TILES_STRIP = (0.62, 0.80)      # плитки «Лукошко/Задания/…» на 1080×2400

    def game_home_vision(self, img=None) -> bool:
        """Главная «Морковска» по OCR: в полосе плиток ≥3 названия разделов.

        Нужно потому, что a11y на главной игры часто не дампится вообще
        (тикает таймер) и текстовый признак не срабатывает.
        """
        import carrotcity_ocr as ocr

        img = img or screenshot()
        y0, y1 = (int(img.height * f) for f in self.GAME_TILES_STRIP)
        # psm 11 читает подписи плиток по отдельности, psm 6 склеивает строку
        blob = " ".join(flat_label(line.text)
                        for line in ocr.ocr_best(img.crop((0, y0, img.width, y1)), psm=11))
        return sum(1 for t in Ui.GAME_TILES if t in blob) >= 3

    def ocr_header_game(self) -> bool:
        """Шапка игры видна по OCR (когда a11y не отдаёт вообще ничего)."""
        return self.header_home_point() is not None

    def header_home_point(self, img=None) -> tuple[int, int] | None:
        """Где нажать, чтобы вернуться на главную игры: ссылка «Морковск».

        Нужно для тупиковых экранов вроде «ПОПЫТКИ НА СЕГОДНЯ ЗАКОНЧИЛИСЬ»,
        где BACK не работает (SPA-маршрут), а a11y пуст (8 ноября прогон не
        смог выйти с него и вернул False из `goto_morkovsk`).
        Тап делается по bbox прочитанного текста, а не по константе.
        """
        import carrotcity_ocr as ocr

        img = img or screenshot()
        head = img.crop((0, int(img.height * 0.04), img.width, int(img.height * 0.15)))
        for line in ocr.ocr_best(head, psm=11):
            if "морковск" in flat_label(line.text):
                return line.cx, line.cy + int(img.height * 0.04)
        return None

    def screen_sig(self) -> str:
        """Сигнатура экрана по дереву a11y (для защиты от зацикливания)."""
        labels = sorted(flat_label(n.text or n.desc) for n in self._nodes if (n.text or n.desc))
        return hashlib.md5(("|".join(labels) + self._xml[:2000]).encode()).hexdigest()

    def escape_fortunata(self) -> bool:
        """Уйти с «ФОРТУНАТЫ» назад в «Морковск». True, если экран был её."""
        if not self.on_fortunata:
            return False
        self.back(wait=3)
        return True

    @property
    def spinning(self) -> bool:
        """Идёт ли анимация колеса.

        Элементы left-hand/right-hand в дереве присутствуют ВСЕГДА, но вне
        анимации у них нулевые bounds — поэтому смотрим на видимость.
        """
        return any(
            self.WHEEL_MARKER in n.label.lower() and n.visible for n in self._nodes
        )

    def has(self, *keys: str) -> bool:
        low = self._xml.lower()
        return all(k.lower() in low for k in keys)

    # -- поиск --
    def find(
        self,
        *keys: str,
        clickable: bool | None = None,
        visible: bool = True,
        prefer_biggest: bool = False,
    ) -> Node | None:
        keys_low = [k.lower() for k in keys]
        found = []
        for n in self._nodes:
            if visible and not n.visible:
                continue
            if clickable is not None and n.clickable != clickable:
                continue
            low = n.label.lower()
            if all(k in low for k in keys_low) and n.label:
                found.append(n)
        if not found:
            return None
        if prefer_biggest:
            return max(found, key=lambda n: n.h)
        return found[0]

    def find_label(self, *names: str, min_h: int = 20) -> Node | None:
        """Узел, у которого текст или описание РОВНО равно одному из имён.

        Нужно для плиток «Морковска»: подпись «Лукошко» мелкая (h≈36 px),
        а `find()` ищет подстроку и не различает «Лукошко» и
        «ВЕРНУТЬСЯ В ЛУКОШКО».
        """
        want = {flat_label(n) for n in names}
        for n in self._nodes:
            if n.h > min_h and flat_label(n.text or n.desc) in want:
                return n
        return None

    def find_button(self, *keys: str, startswith: bool = False) -> Node | None:
        """Кнопка с текстом; берём самую высокую — в дереве бывают дубли 2px.

        startswith=True нужен для кнопок спинов: иначе под фильтр «ПОЙМАТЬ»
        попадает подпись таймера «Бесплатный приз можно поймать через …».
        """
        cands = []
        for n in self._nodes:
            if n.h <= 60 or not n.text.strip():
                continue
            low = n.text.lower()
            if startswith:
                if not low.startswith(keys[0].lower()):
                    continue
                if not all(k.lower() in low for k in keys):
                    continue
            elif not all(k.lower() in low for k in keys):
                continue
            cands.append(n)
        return max(cands, key=lambda n: n.h) if cands else None

    def balance(self) -> int | None:
        """Баланс морковок в шапке игры.

        Три вида шапки:
          * число слева от иконки `morkovka` (в дереве есть узел «morkovka»);
          * иконки в дереве нет — берём единственное крупное число в верхней
            полосе (после обновления 26 ноября пилюля сидит ниже: y ≈ 291…330,
            поэтому границы y1 < 420 и h ≥ 40, а не 320/70);
          * a11y не дампится вовсе (частый случай на игровых экранах) —
            тогда `balance_ocr()`.

        Возвращает None, если шапки игры на экране нет — на экране приза и на
        главной Ozon баланс не показывается, и любое другое число (например
        `675` в шапке «Пункт Ozon») легко спутать с балансом.
        """
        icon = next(
            (n for n in self._nodes if n.text.strip().lower() == "morkovka"),
            None,
        )
        if icon is None:
            cands = [n for n in self._nodes
                     if n.text.strip().isdigit() and n.h >= 40 and n.y1 < 420 and n.x1 > 120]
            if len(cands) == 1:
                return int(cands[0].text.strip())
            # a11y на главной игры часто не дампится — читаем баланс OCR-ом
            return self.balance_ocr()

    def balance_ocr(self) -> int | None:
        """Баланс морковок из шапки по OCR (пилюля «число + 🥕»).

        Иконку-морковку ищем ПО ЦВЕТУ в узкой полосе 0.05…0.15 H и берём только
        КОМПАКТНОЕ пятно (≤ 100×110 px): после обновления 26 ноября пилюля
        переехала (на главной игры y ≈ 184, на «ПОПЫТКИ ЗАКОНЧИЛИСЬ» y ≈ 305),
        а по всей верхней трети уже лезут оранжевые украшения игры
        (37 тыс. оранжевых пикселей одним пятном). Число читаем слева от иконки.

        7 ноября здесь была грубая ошибка: OCR читал «4.5», а регулярка брала
        ТОЛЬКО последнюю цифру → баланс «5» вместо 43–57 (из-за этого
        `--until-done` решил, что морковок нет). Теперь берём ВСЕ цифры
        (`«2 710»` → 2710).
        """
        import numpy as np

        import carrotcity_ocr as ocr

        img = screenshot()
        w, h = img.width, img.height
        y0, y1 = int(h * 0.05), int(h * 0.15)
        a = np.asarray(img.crop((0, y0, w, y1)).convert("RGB")).astype(int)
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        m = (r > 200) & (g > 80) & (g < 180) & (b < 90)

        icons = []                       # (x1, y_abs_1, y_abs_2) компактных пятен
        cols = np.where(m.sum(axis=0) > 2)[0]
        groups, start_x, prev_x = [], None, None
        for x in cols:
            if start_x is None:
                start_x = prev_x = int(x)
                continue
            if x - prev_x > 20:
                groups.append((start_x, prev_x))
                start_x = int(x)
            prev_x = int(x)
        if start_x is not None:
            groups.append((start_x, prev_x))
        for gx1, gx2 in groups:
            seg = m[:, gx1:gx2 + 1]
            ys = np.where(seg.sum(axis=1) > 0)[0]
            if not len(ys):
                continue
            if gx2 - gx1 + 1 <= 100 and ys.max() - ys.min() + 1 <= 110:
                icons.append((gx1, int(ys.min()) + y0, int(ys.max()) + y0))

        boxes = []
        for icon_x1, icon_y1, icon_y2 in icons:
            x0 = max(0, icon_x1 - 300)
            ty0, ty1 = max(0, icon_y1 - 25), min(h, icon_y2 + 25)
            boxes.append((x0, ty0, icon_x1, ty1, 7, 4, 180))
            boxes.append((x0, ty0, icon_x1, ty1, 7, 3, None))
        boxes.append((int(w * 0.32), y0, int(w * 0.62), y1, 8, 3, None))

        for x0, ty0, x1, ty1, psm, up, thr in boxes:
            for line in ocr.ocr_lines(img.crop((x0, ty0, x1, ty1)),
                                      psm=psm, upscale=up, threshold=thr):
                digits = re.sub(r"\D", "", line.text)
                if digits and len(digits) <= 5:
                    return int(digits)
        return None

    # -- питание / блокировка --
    def wake(self, min_interval: float = 20.0) -> list[str]:
        """Разбудить/разблокировать телефон, закрыть шторку, если она открыта.

        Важно: `dumpsys window` содержит имя NotificationShade и когда шторка
        закрыта, поэтому проверяем ТОЛЬКО окно в фокусе — иначе лишний BACK
        выбрасывает приложение на лаунчер.

        Проверка стоит два вызова `dumpsys` (~0.4 с), а в циклах (спины)
        вызывается каждую итерацию — поэтому не чаще, чем раз в
        `min_interval` секунд.
        """
        now = time.time()
        if now - self._waket_at < min_interval:
            return []
        self._waket_at = now
        acted = []
        # Таймауты короткие: `wake()` вызывается в каждом шаге навигации, а
        # 7 ноября зависший/медленный `dumpsys` держал весь прогон без логов.
        power = adb("shell", "dumpsys", "power", timeout=8)
        if "mWakefulness=Asleep" in power or "mWakefulness=Dozing" in power:
            adb("shell", "input", "keyevent", "KEYCODE_WAKEUP", timeout=8)
            time.sleep(2)
            acted.append("wake")

        win = adb("shell", "dumpsys", "window", timeout=10)
        if "isKeyguardShowing=true" in win or "mDreamingLockscreen=true" in win:
            self.swipe(self.w // 2, int(self.h * 0.87), self.w // 2, int(self.h * 0.17))
            time.sleep(2)
            acted.append("unlock")

        focus = self.focus_window(win)
        if any(m in focus.lower() for m in SECURE_OVERLAYS):
            adb("shell", "input", "keyevent", "KEYCODE_BACK", timeout=8)
            time.sleep(1.2)
            acted.append("biometric")
            focus = ""
        if "NotificationShade" in focus:
            # сворачиваем шторку командой: BACK со шторки иногда уводит на лаунчер
            adb("shell", "cmd", "statusbar", "collapse", timeout=8)
            acted.append("shade")

        pkg = self.close_foreign_dialog(focus)
        if pkg:
            acted.append(f"dialog:{pkg}")
        return acted

    DIALOG_PACKAGES = ("com.android.vending", "com.google.android.gms",
                       "com.android.packageinstaller", "com.google.android.packageinstaller")
    LAUNCHER_MARKS = ("launcher", "nexuslauncher", "mihome", "home")

    def foreign_dialog(self, win: str | None = None) -> str:
        """Пакет чужого окна поверх приложения (диалог/обновление), иначе "".

        Ловили 5 ноября: Google Play показал «Доступно обновление», adb-тапы
        уходили в него, а скрипт крутил «приложение не на переднем плане —
        запускаю» и в итоге вис на дампах.
        """
        win = win if win is not None else self.focus_window()
        if not win or APP_PACKAGE in win:
            return ""
        low = win.lower()
        if any(mark in low for mark in self.LAUNCHER_MARKS):
            return ""                       # рабочий стол — это не диалог
        m = re.search(r"u0 ([\w.]+)/", win)
        return m.group(1) if m else ""

    def close_foreign_dialog(self, focus: str | None = None) -> str:
        """Закрыть чужое окно поверх приложения. Возвращает имя пакета."""
        pkg = self.foreign_dialog(focus)
        if not pkg:
            return ""
        node = self.find_label("закрыть диалоговое окно", min_h=30)
        if node is None:
            for n in self._nodes:
                if flat_label(n.desc or n.text).startswith("закрыть диалоговое"):
                    node = n
                    break
        if node is not None:
            self.tap_node(node, wait=1.5)
        else:
            self.back(wait=1.5)
        return pkg

    def focus_window(self, win: str | None = None) -> str:
        """Окно в фокусе, например `Window{abc u0 ru.ozon.app.android/...}`."""
        out = win if win is not None else adb("shell", "dumpsys", "window", timeout=10)
        m = re.search(r"mCurrentFocus=(Window\{[^}]*\})", out)
        return m.group(1) if m else ""

    def foreground(self) -> str:
        """Пакет приложения в фокусе (пустая строка, если не разобрали)."""
        m = re.search(r"Window\{\S+ \S+ ([^/ ]+)/", self.focus_window())
        return m.group(1) if m else ""

    def restart_app(self) -> None:
        adb("shell", "am", "force-stop", APP_PACKAGE)
        time.sleep(1)
        adb("shell", "am", "start", "-n", APP_ACTIVITY)
        time.sleep(5)

    def wait_settled(self, tries: int = 15, delay: float = 2.0) -> None:
        """Ждём, пока колесо Лукошка перестанет крутиться."""
        self.refresh()
        for _ in range(tries):
            if not self.spinning:
                return
            time.sleep(delay)
            self.refresh()


# --- «зрение»: экран игры часто недоступен через uiautomator ---------------

OZON_YELLOW = (255, 197, 36)   # цвет больших кнопок в «Морковске»


TOP_SAFE = 120        # выше — статус-бар (тап/свайп оттуда раскрывает «шторку»)
BOTTOM_SAFE = 120     # ниже — зона системных жестов

BONUS_RE = re.compile(r"ежедневн|дневн|евные|невные", re.I)   # «ЕЖЕДНЕВНЫЕ»
BONUS_SUB_RE = re.compile(r"заходите в морковск|бесплатные морковки", re.I)


def bonus_modal_on(img) -> bool:
    """Открыта модалка «ЕЖЕДНЕВНЫЕ МОРКОВКИ» (canvas — в a11y её обычно нет).

    OCR на этой модалке обрезает первую букву заголовка: вместо
    «ЕЖЕДНЕВНЫЕ МОРКОВКИ» читается «невные-», «орковки» (6 ноября из-за этого
    бонус не забрали, а модалка была закрыта). Поэтому признаков два: заголовок
    в любой обрезанной форме ИЛИ подзаголовок «заходите в Морковск каждый день»,
    который в этой модалке есть всегда.
    """
    import carrotcity_ocr as ocr

    head = img.crop((0, int(img.height * 0.06), img.width, int(img.height * 0.35)))
    lines = ocr.ocr_best(head, psm=6)
    text = " ".join(flat_label(line.text) for line in lines)
    if BONUS_SUB_RE.search(text):
        return True
    return bool(BONUS_RE.search(text) and "рковк" in text)


def flat_label(s: str) -> str:
    """Нормализация текста/описания узла для сравнений."""
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip().lower()


# OCR регулярно читает кириллицу латиницей («Участвовать» → «YuacTBOBaTb»).
OCRLAT = str.maketrans("yucaoeкxptmhb", "учсаовкxртмнв")


def ocr_norm(s: str) -> str:
    """Текст с латинскими «двойниками» кириллицы для поиска русских слов."""
    low = flat_label(s).translate(OCRLAT)
    return low


# Системные оверлеи, которые блокируют скриншот (FLAG_SECURE): запрос
# биометрии OnePlus/Android. 10 ноября из-за него `screencap` отдавал 0 байт,
# и падал весь daily-прогон («screencap не дал картинку за 3 попытки»).
SECURE_OVERLAYS = ("biometricprompt", "biometricdialog", "biometricpromptview")


def secure_overlay() -> str:
    """Окно в фокусе, если это системный оверлей с запретом скриншотов.

    Проверяем ТОЛЬКО окно в фокусе: `com.android.systemui` встречается в
    `dumpsys window` всегда (список окон), по нему ловились ложные срабатывания.
    """
    win = adb("shell", "dumpsys", "window", timeout=8)
    import re as _re
    m = _re.search(r"mCurrentFocus=(Window\{[^}]*\})", win)
    if not m:
        return ""
    focus = m.group(1)
    return focus if any(k in focus.lower() for k in SECURE_OVERLAYS) else ""


def dismiss_secure_overlay() -> bool:
    """Закрыть запрос биометрии/системный оверлей (BACK). True, если был."""
    if not secure_overlay():
        return False
    adb("shell", "input", "keyevent", "KEYCODE_BACK", timeout=8)
    time.sleep(1.5)
    return True


# Канал скриншота. Сырой RGBA (10.4 МБ) быстрее PNG, только если канал adb
# реально быстрый: замеры 15 ноября — 0.75 с против 1.05 с. Но на плохом
# кабеле/порте сырой поток становится катастрофой: 28 ноября он шёл ~10 с
# (1 МБ/с), и весь прогон растянулся вдвое (навигация 121 с, задания 734 с,
# спины по 43 с — «вращение не началось за 10.0 с» было ровно одним скриншотом).
# Поэтому режим АДАПТИВНЫЙ и запоминается в state.json:
#   * пробуем raw; если кадр пришёл дольше RAW_MAX_SECONDS — переключаемся на
#     PNG и больше raw не трогаем (решение переживает перезапуск скрипта);
#   * формат проверяем по заголовку (w, h, format=1/RGBA_8888).
RAW_MAX_SECONDS = 2.5
_RAW_SHOT_OK = True
_SHOT_MODE: str | None = None          # None → ещё не знаем (читаем из state)


def _screenshot_raw():
    """Кадр без PNG: None — пустой поток, ValueError — канал не подходит."""
    import struct

    import numpy as np
    from PIL import Image

    buf = adb("exec-out", "screencap", binary=True)
    if not buf:
        return None                       # экран защищён (FLAG_SECURE) — как и у PNG
    if len(buf) < 16:
        return None
    w, h, fmt = struct.unpack("<III", buf[:12])
    if fmt != 1 or w <= 0 or h <= 0 or len(buf) - 16 != w * h * 4:
        raise ValueError(f"raw screencap: неожидаемый формат w={w} h={h} fmt={fmt}")
    arr = np.frombuffer(buf[16:], dtype="uint8").reshape(h, w, 4)
    return Image.fromarray(np.ascontiguousarray(arr[:, :, :3]), "RGB")


def _shot_mode() -> str:
    """Режим скриншота: "raw" | "png" (кэшируется в state.json между запусками)."""
    global _SHOT_MODE
    if _SHOT_MODE is None:
        forced = os.environ.get("CARROTCITY_SHOT_MODE", "").strip().lower()
        if forced in ("raw", "png"):
            _SHOT_MODE = forced      # ручная проверка канала: CARROTCITY_SHOT_MODE=raw
            return _SHOT_MODE
        try:
            _SHOT_MODE = str(load_state().get("shot_mode") or "raw")
        except Exception:                                # noqa: BLE001
            _SHOT_MODE = "raw"
    return _SHOT_MODE


def _set_shot_mode(mode: str) -> None:
    global _SHOT_MODE, _RAW_SHOT_OK
    if _SHOT_MODE == mode:
        return
    _SHOT_MODE = mode
    _RAW_SHOT_OK = mode == "raw"
    try:
        st = load_state()
        st["shot_mode"] = mode
        save_state(st)
    except Exception:                                    # noqa: BLE001
        pass


def screenshot(tries: int = 3):
    """Скриншот экрана как PIL.Image (RGB).

    `adb exec-out screencap` изредка отдаёт обрезанный/пустой поток —
    тогда PIL падает с UnidentifiedImageError. Повторяем, а не валим весь
    прогон: на живом прогоне 3 ноября это ломало выполнение заданий.

    7 ноября так упал весь `daily.py` (все этапы сразу: «screencap не дал
    картинку за 2 попытки»). Поэтому теперь есть второй канал:
    `adb shell screencap -p /sdcard/...` + `adb pull` (иногда exec-out
    обрезает поток, а файл на телефоне пишется целиком).
    """
    global _RAW_SHOT_OK
    from PIL import Image

    last: Exception | None = None

    def _try(raw: bytes):
        img = Image.open(io.BytesIO(raw))
        img.load()
        return img.convert("RGB")

    if _shot_mode() == "png":
        _RAW_SHOT_OK = False
    for i in range(tries):
        if _RAW_SHOT_OK:
            t_raw = time.perf_counter()
            try:
                img = _screenshot_raw()
                if img is not None:
                    took = time.perf_counter() - t_raw
                    if took > RAW_MAX_SECONDS:
                        # Канал медленный: сырые 10 МБ идут дольше PNG.
                        _set_shot_mode("png")
                    return img
            except Exception:                    # noqa: BLE001 — канал не подошёл
                _set_shot_mode("png")
        raw = adb("exec-out", "screencap", "-p", binary=True)
        try:
            return _try(raw)
        except Exception as exc:                     # noqa: BLE001
            last = exc
            # пустой поток = экран защищён (биометрия/DRM): закрываем оверлей
            if dismiss_secure_overlay():
                continue

        # запасной канал: файл на устройстве, затем pull
        path = "/sdcard/pi-shot.png"
        try:
            adb("shell", "screencap", "-p", path)
            local = Path(tempfile.gettempdir()) / "pi-shot.png"
            adb("pull", path, str(local))
            return _try(local.read_bytes())
        except Exception as exc:                     # noqa: BLE001
            last = exc
        time.sleep(0.7 * (i + 1))
    raise RuntimeError(f"screencap не дал картинку за {tries} попытки: {last}")


def find_yellow_button(img, y_from: float = 0.45, min_cover: float = 0.5, min_height: int = 40):
    """Найти большую жёлтую кнопку (ПОЙМАТЬ / КУПИТЬ БИЛЕТ) по цвету.

    Возвращает (cx, cy, height) в пикселях экрана или None.
    Поиск полос снизу: у кнопки почти вся строка пикселей жёлтая, поэтому
    порог по доле покрытия надёжно отсекает картинки и иконки.
    """
    w, h = img.size
    px = img.load()
    step = 4
    bands, cur = [], None
    for y in range(int(h * y_from), h):
        yellow = 0
        for x in range(0, w, step):
            r, g, b = px[x, y]
            if r > 195 and 140 < g < 215 and b < 95:
                yellow += 1
        cover = yellow / (w / step)
        if cover > min_cover:
            cur = [y, y] if cur is None else [cur[0], y]
        else:
            if cur and cur[1] - cur[0] >= min_height:
                bands.append(tuple(cur))
            cur = None
    if cur and cur[1] - cur[0] >= min_height:
        bands.append(tuple(cur))
    if not bands:
        return None
    y1, y2 = max(bands, key=lambda b: b[1] - b[0])
    return w // 2, (y1 + y2) // 2, y2 - y1


def wait_screen_stable(ui, timeout: float = 25.0, diff: float = 0.004) -> None:
    """Ждать, пока экран перестанет меняться (колесо докрутилось)."""
    from PIL import ImageChops, ImageStat

    def small():
        return screenshot().resize((60, 133))

    prev = small()
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(2)
        cur = small()
        stat = ImageStat.Stat(ImageChops.difference(prev, cur))
        if sum(stat.mean) / 3 < diff:
            return
        prev = cur


class QuietNotifications:
    """Тихий режим (DND) на время прогона: без всплывающих уведомлений.

    10 ноября пользователь видел, как во время прокрутки заданий «дёргается
    шторка». Это heads-up уведомления Ozon: они выезжают сверху, перекрывают
    шапку и перехватывают тапы. `adb shell cmd notification set_dnd none`
    работает без root (проверено), а `zen_mode` восстанавливается в конце.
    """

    def __init__(self) -> None:
        self.prev: str = ""
        self.changed = False

    @staticmethod
    def mode() -> str:
        return (adb("shell", "settings", "get", "global", "zen_mode", timeout=8) or "").strip()

    def __enter__(self) -> "QuietNotifications":
        self.prev = self.mode()
        if self.prev == "0":                 # 0 = выключено (обычный режим)
            adb("shell", "cmd", "notification", "set_dnd", "none", timeout=8)
            self.changed = True
        return self

    def __exit__(self, *exc) -> None:
        if self.changed:
            adb("shell", "cmd", "notification", "set_dnd", "off", timeout=8)


class KeepAlive:
    """Телефон гаснет через ~15 с; безвредные тапы в угол не дают уснуть."""

    def __init__(self, period: float = 4.0, spot: tuple[int, int] = (5, 5)):
        self.period = period
        self.spot = spot
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "KeepAlive":
        def loop():
            while not self._stop.is_set():
                subprocess.run(
                    ["adb", "shell", "input", "tap", str(self.spot[0]), str(self.spot[1])],
                    capture_output=True,
                )
                self._stop.wait(self.period)

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


# --- игра -------------------------------------------------------------------

MORKOVSK_TITLE = "Морковск"
LUKOSHKO_TITLE = "ЛУКОШКО С ПРИЗАМИ"
DAILY_TASK = "Заходите в Морковск каждый день"
VISIT_TASK = "Посетите раздел"

# --- признаки экранов Ozon по OCR (6 ноября) ---------------------------------
# Раньше профиль опознавался по подстрокам «избранное»/«покупки», а они есть
# и на главной Ozon (реклама «деньги на покупки…»). Из-за этого главная
# считалась профилем и скрипт слепо тапал (540,1008) — а там плитка
# «Билеты / Ozon и отели» → открывался Ozon Travel. Теперь порядок проверок
# строгий, а карточка игры ищется ТОЛЬКО по прочитанному тексту.
OZON_HOME_MARKS = ("искать на ozon", "пункт ozon")
# Шапка главной Ozon. 25 ноября адрес в шапке стал «Курьером: Дом2» вместо
# «Пункт Ozon: ул. …» — без этого главная распознавалась как «other», и
# навигация уходила в BACK/перезапуск до дедлайна. Проверяем ТОЛЬКО шапку:
# в теле профиля есть «доставлен курьером», и профиль нельзя путать с главной.
HOME_HEAD_MARKS = ("искать на ozon", "пункт ozon", "курьером")
PROFILE_MARKS = ("в службе доставки", "ждут отзыва", "вы смотрели",
                 "ozon карта", "финансы", "джекпот")
FOREIGN_MARKS = ("ozon travel", "авиабилеты", "в корзину", "купить сейчас",
                 "доставим", "билеты и отели", "оформить заказ",
                 "ozon банк", "ozon bank")    # «Финансы»/банк Ozon — чужой экран
# Рекламная шторка «350 морковок от Ozon Банка» поверх главной. Появляется
# сама через ~10 с после ПЕРВОГО за день запуска приложения и закрывает
# половину экрана — 17 ноября из-за неё навигация в игру не смогла
# определить экран и ушла в BACK/перезапуск до дедлайна.
# Фразы только из этой рекламы (в игре таких нет): одного совпадения достаточно,
# потому что шторка бывает прочитана частично (она выезжает).
PROMO_MARKS = ("морковок от ozon", "платите любую покупку",
               "бесплатной картой и получите", "шанс выиграть ценные")
GAME_CARD_MARKS = ("джекпот",)          # заголовок карточки входа в игру


def promo_banner(img) -> bool:
    """На экране рекламная шторка Ozon Банка («350 морковок от Ozon…»).

    Читаем ТОЛЬКО нижнюю половину (шторка занимает 0.47…1.0 H) — один OCR
    полосы, ~0.8 с. Достаточно ОДНОГО признака: 21 ноября шторка была на
    экране, но прочиталась частично и старое правило (≥ 2 признака) её
    пропускало.
    """
    import carrotcity_ocr as ocr

    h = img.height
    band = img.crop((0, int(h * 0.42), img.width, int(h * 0.92)))
    # Одна полярность (тёмный текст на светлой шторке) и без `ocr_best`:
    # на главной Ozon полный проход стоил 4–6 с, а этот — ~2 с.
    for line in ocr.ocr_lines(band, psm=6):
        if any(m in flat_label(line.text) for m in PROMO_MARKS):
            return True
    return False



class CarrotCity:
    def __init__(self, dry_run: bool = False, verbose: bool = True):
        self.ui = Ui()
        self.dry_run = dry_run
        self.verbose = verbose

    def log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    # -- навигация --
    def open_app(self, settle: float = 9.0) -> None:
        """Запустить приложение и дать ему «устояться» перед первым тапом.

        Рекламная шторка Ozon Банка вылезает через ~10 с после старта (видео
        15.11: 11-я секунда). Если жать вкладки сразу, тап попадает в рекламу
        — так и вышло 20 ноября. Поэтому ждём до `settle` секунд, закрываем
        чужие окна (Google Play «Перезапустить приложение?») и шторку.
        """
        adb("shell", "am", "start", "-n", APP_ACTIVITY)
        deadline = time.time() + max(3.0, settle)
        while time.time() < deadline:
            time.sleep(1.5)
            if self.ui.foreground() == APP_PACKAGE:
                break
        time.sleep(2.0)                      # окно уже есть, но оно ещё рисуется
        # a11y-дамп на главной Ozon не даётся («could not get idle state»:
        # бегущая лента) и стоит 10–15 с на попытку — не тратим его здесь.
        self.ui.stale = True
        self.ui.wake()                       # чужие окна/шторка уведомлений
        self.dismiss_promo()                 # реклама Ozon Банка, если выехала

    # Доля экрана для тапа по карточке «Джекпот 15 млн ₽» на профиле.
    # Блоки профиля (Избранное / Покупки / В службе доставки / Джекпот / Финансы)
    # рисуются не в нативном дереве, поэтому по тексту их не найти — только по
    # координатам. Значение проверено на 1080×2400 при профиле, прокрученном вверх.
    # Координаты нижней навигации Ozon (проверены, AGENTS §3)
    OZON_PROFILE_TAB = (0.914, 0.914)      # «Мой Ozon», 1080×2400 → (987, 2194)

    NAV_ICON_BAND = (0.895, 0.945)     # полоса иконок нижней навигации (доля H)
    NAV_BAR_Y = 0.914                  # центр панели вкладок (доля H)

    def nav_icons(self, img=None) -> list[int]:
        """Центры иконок нижней навигации — по ПИКСЕЛЯМ, без a11y и OCR.

        После обновления Ozon 19.45 `uiautomator dump` на главной стабильно
        отдаёт «could not get idle state» (дерево пустое), а подписи вкладок
        OCR не читает («m) a ® о»). Иконки при этом видны: 6 штук в ряд,
        шаг ~179 px при ширине 1080 — их и ищем.
        """
        import numpy as np

        img = img or screenshot()
        a = np.asarray(img.convert("L")).astype(int)
        y0 = int(img.height * self.NAV_ICON_BAND[0])
        y1 = int(img.height * self.NAV_ICON_BAND[1])
        cols = (a[y0:y1] < 180).sum(axis=0)
        groups, start, prev = [], None, None
        for x in np.where(cols >= 4)[0]:
            if start is None:
                start = prev = int(x)
                continue
            if x - prev > 14:
                groups.append((start, prev))
                start = int(x)
            prev = int(x)
        if start is not None:
            groups.append((start, prev))
        return [(g[0] + g[1]) // 2 for g in groups if 20 <= g[1] - g[0] <= 140]

    def nav_tab_point(self, img=None, name: str = "мой ozon"):
        """Точка вкладки нижней навигации: OCR подписи, иначе позиция иконки.

        Нужна потому, что слепой тап по координате (0.914·W, 0.914·H) попадал
        в рекламную шторку Ozon Банка, если она выехала поверх главной
        (20 ноября: «нажал на всплывшей рекламе»). Поэтому источник точки —
        что-то ПРОЧИТАННОЕ или ИЗМЕРЕННОЕ на этом же кадре:

          1) OCR подписи вкладки (мелкие серые подписи читаются редко);
          2) позиция иконки в нижней панели (26 ноября: a11y на главной
             перестал дампиться, а подписи OCR не читает — остаются иконки).
             «Мой Ozon» — правая вкладка; берём центр последней иконки.
        """
        import carrotcity_ocr as ocr

        img = img or screenshot()
        top = int(img.height * 0.86)
        for line in ocr.ocr_best(img.crop((0, top, img.width, int(img.height * 0.96))), psm=11):
            if name in flat_label(line.text):
                return line.cx, line.cy + top
        icons = self.nav_icons(img)
        if len(icons) >= 4:                       # панель навигации на месте
            return icons[-1], int(img.height * self.NAV_BAR_Y)
        return None

    def nav_strip_text(self, img=None) -> str:
        """Текст нижней полосы навигации (0.86…0.96 H) — для диагностики."""
        import carrotcity_ocr as ocr

        img = img or screenshot()
        top = int(img.height * 0.86)
        band = img.crop((0, top, img.width, int(img.height * 0.96)))
        txt = " ".join(flat_label(line.text) for line in ocr.ocr_best(band, psm=11))
        return txt[:80]

    def ozon_profile_tab_point(self, img=None):
        """Точка вкладки «Мой Ozon»: a11y-узел, иначе OCR полосы навигации.

        Слепой тап по координате (0.914·W, 0.914·H) убран: 20 ноября он попал
        в рекламную шторку Ozon Банка, выехавшую поверх главной. OCR эту полосу
        на живой главной часто не читает (мелкие серые подписи), поэтому None
        здесь — нормальный ответ, и тап тогда просто не делается.
        """
        node = self.ui.find("Мой Ozon") or self.ui.find("мой ozon")
        if node:
            return node.center
        return self.nav_tab_point(img)

    def tap_blind_ok(self) -> bool:
        """Можно ли сейчас жать «по памяти» — нет ли рекламы/чужого окна.

        Любая слепая координата опасна, если поверх приложения вылезла шторка:
        тап уходит в рекламу (20 ноября). Поэтому перед слепым тапом
        проверяем рекламу и чужое окно.
        """
        if promo_banner(screenshot()):
            self.log("• поверх экрана рекламная шторка — слепой тап отменён")
            self.dismiss_promo()
            return False
        if self.ui.foreign_dialog():
            self.log("• поверх экрана чужое окно — закрываю, слепой тап отменён")
            self.ui.close_foreign_dialog()
            return False
        return True

    def _taps_blind(self, img_helper: bool = False) -> bool:
        """Шаг навигации без a11y: по OCR верхней полосы и координатам.

        Возвращает True, если что-то нажали (значит, надо продолжать цикл).
        """
        import carrotcity_ocr as ocr

        img = screenshot()
        head = img.crop((0, 0, img.width, int(img.height * 0.28)))
        blob = " ".join(flat_label(line.text) for line in ocr.ocr_best(head, psm=6))
        if "искать на ozon" in blob or "пункт ozon" in blob:
            pt = self.ozon_profile_tab_point(img)
            if pt is None:
                self.log(f"• вкладка «Мой Ozon» не найдена (внизу: "
                         f"«{self.nav_strip_text(img)}») — не жму вслепую")
                if promo_banner(img):
                    self.dismiss_promo()
                else:
                    self.ui.swipe(self.ui.w // 2, int(self.ui.h * 0.55),
                                  self.ui.w // 2, int(self.ui.h * 0.95))
                    time.sleep(1.0)
                return True
            self.log(f"• главная Ozon без a11y — жму «Мой Ozon» {pt}")
            self.ui.tap(*pt, wait=3)
            return True
        pt = self.game_entry_point(img)
        if pt:
            self.log(f"• профиль без a11y — жму карточку игры ({pt[0]},{pt[1]})")
            self.ui.tap(*pt, wait=5)
            return True
        if "морковск" in blob:
            # мы в игре, но что-то перекрывает главную (модалка/оверлей)
            self.log("• в игре, но главная перекрыта — закрываю оверлей BACK")
            self.ui.back(wait=2)
            return True
        self.log("• a11y пуст, экран не опознан — жду кадр")
        time.sleep(2)
        return False

    def is_game_home(self, img=None) -> bool:
        """Главная игры: плитки в a11y или (если дамп не дался) по зрению."""
        return self.ui.on_game_home or self.ui.game_home_vision(img)

    def screen_kind(self, img=None, game_checked: bool = False) -> str:
        """Что на экране: game | ozon_home | profile | foreign | other — по OCR.

        a11y на игровых экранах часто не дампится, поэтому «где мы» решаем
        зрением: шапка (3…13 % высоты), тело (15…62 %).

        Порядок важен (6 ноября): на главной Ozon в рекламном тексте есть
        «деньги на покупки», из-за чего прежняя проверка считала её профилем.
        Поэтому сначала «игра», затем «главная Ozon», и только потом «профиль».
        """
        import carrotcity_ocr as ocr

        img = img or screenshot()
        if not game_checked and self.is_game_home(img):
            return "game"
        h = img.height
        head = img.crop((0, int(h * 0.03), img.width, int(h * 0.13)))
        body = img.crop((0, int(h * 0.15), img.width, int(h * 0.62)))
        foot = img.crop((0, int(h * 0.60), img.width, int(h * 0.95)))

        def band_text(band) -> str:
            """Текст полосы: сначала один проход (тёмное на светлом), потом
            `ocr_best` — если первый ничего не дал (тёмная тема/белый текст).

            26 ноября на главной Ozon `ocr_best` по двум полосам стоил 8 с
            (две полярности), а хватает одной — это половина времени навигации.
            """
            lines = ocr.ocr_lines(band, psm=11)
            if not any(line.text.strip() for line in lines):
                lines = ocr.ocr_best(band, psm=11)
            return " ".join(flat_label(line.text) for line in lines)

        htext = " ".join(flat_label(line.text) for line in ocr.ocr_best(head, psm=11))
        btext = band_text(body)
        ftext = band_text(foot)
        if "морковск" in htext:
            return "game"                   # подстраница игры (шапка «Морковск»)
        # Рекламная шторка проверяется ДО главной/профиля: она перекрывает
        # пол-экрана, и без этого 17 ноября экран считался «other» → BACK →
        # реклама снова → перезапуск по кругу до дедлайна.
        promo_hits = sum(1 for m in PROMO_MARKS if m in ftext or m in btext)
        if promo_hits >= 1:
            return "promo"
        if any(mark in htext for mark in HOME_HEAD_MARKS):
            return "ozon_home"
        if any(mark in htext or mark in btext for mark in OZON_HOME_MARKS):
            return "ozon_home"
        if any(mark in btext for mark in PROFILE_MARKS):
            return "profile"
        if any(mark in btext or mark in ftext for mark in FOREIGN_MARKS):
            return "foreign"                # товар/сервис Ozon — не наш экран
        return "other"                       # модалка/подстраница/диалог

    def game_entry_point(self, img=None) -> tuple[int, int] | None:
        """Куда нажать на профиле, чтобы открыть «Морковск».

        Ищем карточку по прочитанному заголовку «Джекпот …» и жмём кнопку
        «Участвовать» внутри неё (а если не прочиталась — сам заголовок).
        Слепых координат больше нет: (540,1008) на главной Ozon — это плитка
        «Билеты / Ozon и отели», то есть Ozon Travel (6 ноября).
        """
        import carrotcity_ocr as ocr

        img = img or screenshot()
        h = img.height
        lines = [l for l in ocr.ocr_best(img, psm=11) if l.y2 < h * 0.85]
        heads = sorted((l for l in lines
                        if any(m in flat_label(l.text) for m in GAME_CARD_MARKS)),
                       key=lambda l: l.cy)
        for head in heads:
            if head.cy < h * 0.12:
                continue                    # «Джекпот» в шапке — не карточка входа
            inside = [l for l in lines
                      if head.cy <= l.cy <= head.cy + int(h * 0.14)
                      and "участв" in ocr_norm(l.text)]
            if inside:
                return inside[0].cx, inside[0].cy
            return head.cx, head.cy + int(h * 0.01)
        return None

    def dismiss_promo(self) -> bool:
        """Закрыть рекламную шторку Ozon Банка (BACK → тап выше → свайп вниз).

        Признак закрытия — `promo_banner()` больше не срабатывает.
        """
        if not promo_banner(screenshot()):
            return True
        self.log("• рекламная шторка (Ozon Банк) — закрываю BACK")
        self.ui.back(wait=1.5)
        if not promo_banner(screenshot()):
            return True
        # BACK не помог (шторка не отдаёт back): тап по затемнённой области
        # выше шторки — стандартный способ закрытия bottom sheet.
        self.log("• шторка не закрылась — тап выше неё")
        self.ui.tap(self.ui.w // 2, int(self.ui.h * 0.28), wait=1.5)
        if not promo_banner(screenshot()):
            return True
        self.log("• шторка всё ещё там — свайп вниз")
        self.ui.swipe(self.ui.w // 2, int(self.ui.h * 0.55),
                      self.ui.w // 2, int(self.ui.h * 0.97))
        time.sleep(1.0)
        return not promo_banner(screenshot())

    def goto_morkovsk(self, attempts: int = 8, max_seconds: float = 120.0) -> bool:
        """Довести приложение до главного экрана игры «Морковск».

        Навигация решается ЗРЕНИЕМ, а не деревом a11y: на игровых экранах
        `uiautomator dump` часто падает, а решения по устаревшему дереву
        уводили скрипт на профиль и обратно (5 ноября это и зациклилось).

        Порядок по типу экрана (`screen_kind`):
          * главная игры (плитки) — готово;
          * профиль Ozon — тап по карточке «Джекпот»;
          * главная Ozon — тап по вкладке «Мой Ozon»;
          * остальное (подстраница игры, модалка) — бонус, затем «Морковск»
            в шапке (это ссылка домой), в крайнем случае BACK.

        max_seconds — общий дедлайн: 7 ноября прогон молча висел на первом
        шаге (медленные dumpsys + всплывшее уведомление) без единой строки в
        логе. Лучше честно сдаться, чем блокировать расписание.
        """
        state = load_state()
        tries: dict[str, int] = {}
        restarts = 0
        deadline = time.time() + max_seconds
        for _ in range(attempts):
            if time.time() > deadline:
                self.log(f"• навигация не уложилась в {max_seconds:.0f} с — прекращаю")
                break
            self.ui.wake()
            img = screenshot()

            # Реклама проверяется ПЕРВОЙ и на этом же кадре: a11y-узел «Мой Ozon»
            # остаётся в дереве и под шторкой, поэтому тап по его координате всё
            # равно попал бы в рекламу. Пока шторка на экране — тапов не делаем.
            if promo_banner(img):
                self.log("• рекламная шторка (Ozon Банк) — закрываю, тапов не делаю")
                self.dismiss_promo()
                self.ui.stale = True
                continue

            if self.is_game_home(img):
                self.log("• в «Морковске»")
                state.pop("jackpot_tap_failed", None)
                save_state(state)
                return True

            kind = self.screen_kind(img, game_checked=True)   # выше уже проверили
            tries[kind] = tries.get(kind, 0) + 1
            if tries[kind] > 3:
                if restarts >= 2:
                    self.log("• экран не меняется — прекращаю попытки")
                    break
                restarts += 1
                self.log(f"• экран «{kind}» не меняется — перезапускаю приложение")
                self.ui.restart_app()
                tries.clear()
                continue

            if kind == "ozon_home":
                # Вкладку ищем по a11y-узлу, затем по OCR подписи, затем по
                # ИКОНКЕ в нижней панели (26 ноября дамп на главной перестал
                # даваться вовсе, а подписи OCR не читает). Слепой тап по
                # координате убран: 20 ноября он попал в рекламную шторку.
                # `refresh` здесь не делаем — на анимированной главной дамп
                # занимает 10–15 с и всегда проваливается.
                pt = self.ozon_profile_tab_point(img)
                if pt:
                    self.log(f"• главная Ozon — жму «Мой Ozon» {pt}")
                    self.ui.tap(*pt, wait=3)
                elif promo_banner(img):
                    self.log("• поверх главной шторка Ozon Банка — закрываю")
                    self.dismiss_promo()
                else:
                    # Ни узла, ни прочитанной подписи: не жмём вслепую (20 ноября
                    # такой тап попал в рекламу). Свайп вниз безопасен: на главной
                    # он листает ленту в начало, а лист/шторку — закрывает.
                    # В лог пишем, что было внизу — чтобы узнать рекламу в другой раз.
                    self.log(f"• вкладка «Мой Ozon» не найдена (внизу: "
                             f"«{self.nav_strip_text(img)}») — не жму вслепую, свайп вниз")
                    self.ui.swipe(self.ui.w // 2, int(self.ui.h * 0.55),
                                  self.ui.w // 2, int(self.ui.h * 0.95))
                    time.sleep(1.0)
                self.ui.stale = True
                continue

            if kind == "promo":
                if not self.dismiss_promo():
                    self.log("• рекламную шторку не удалось закрыть — перезапускаю приложение")
                    self.ui.restart_app()
                    tries.clear()
                self.ui.stale = True
                continue

            if kind == "foreign":
                self.log("• открылся товар/сервис Ozon — закрываю BACK")
                self.ui.back(wait=2)
                self.ui.stale = True
                continue

            if kind == "profile":
                pt = self.game_entry_point(img)
                if pt is None:
                    # профиль дорисовывается: 14 ноября карточка «Джекпот» не
                    # распозналась на первом кадре, скрипт ушёл прокручивать и
                    # потерял профиль. Даём второй шанс без прокрутки.
                    time.sleep(1.5)
                    img = screenshot()
                    pt = self.game_entry_point(img)
                if pt:
                    self.log(f"• тап по карточке игры «Джекпот» ({pt[0]},{pt[1]})")
                    self.ui.tap(*pt, wait=4)
                    self.ui.stale = True
                    continue
                # карточки не видно — она бывает выше или ниже по профилю
                if tries[kind] == 1:
                    self.log("• карточки игры не видно — прокручиваю профиль вверх")
                    self.ui.scroll_up()
                elif tries[kind] == 2:
                    self.log("• прокручиваю профиль вниз")
                    self.ui.scroll_down()
                else:
                    self.log("• карточки игры нет на профиле — BACK")
                    self.ui.back(wait=2)
                self.ui.stale = True
                continue

            # «остальное»: подстраница игры или модалка
            res = self.claim_bonus_modal(img)
            if res in ("claimed", "dry"):
                continue
            if self.ui.foreground() != APP_PACKAGE:
                self.log("• приложение не на переднем плане — запускаю")
                self.open_app()
                self.ui.stale = True
                continue
            title = None if self.ui.stale else self.ui.game_title_node
            home = self.ui.header_home_point(img) if title is None else None
            if tries[kind] <= 1 and title is not None:
                self.log(f"• «Морковск» в шапке — на главную ({title.center})")
                self.ui.tap_node(title, wait=3)
            elif tries[kind] <= 2 and home is not None:
                # тап по ПРОЧИТАННОЙ ссылке «Морковск», а не по константе:
                # 7 ноября слепой тап (529,187) попал во всплывшее уведомление
                self.log(f"• «Морковск» в шапке (OCR) — на главную {home}")
                self.ui.tap(*home, wait=3)
            else:
                self.log("• BACK (выходим из подстраницы/модалки)")
                self.ui.back(wait=2)
            self.ui.stale = True

        self.ui.refresh(retries=1)
        if self.is_game_home():
            state.pop("jackpot_tap_failed", None)
            save_state(state)
            return True
        state["jackpot_tap_failed"] = True
        save_state(state)
        self.log(
            "! не смог сам открыть «Морковск».\n"
            "  Откройте игру вручную: вкладка «Мой Ozon» → карточка «Джекпот 30 млн ₽»."
        )
        return False

    def goto_lukoshko(self, attempts: int = 5) -> bool:
        if not self.goto_morkovsk():
            self.log("✗ не удалось открыть «Морковск»")
            return False
        for _ in range(attempts):
            self.ui.refresh()
            if self.ui.has(LUKOSHKO_TITLE):
                self.log("• «Лукошко с призами» открыто")
                return True
            if self.ui.tap_text("Лукошко", clickable=True, wait=5):
                self.log("• тап по плитке «Лукошко»")
                continue
            # иногда плитка ниже экрана
            self.ui.scroll_down()
        self.ui.refresh()
        return self.ui.has(LUKOSHKO_TITLE)

    def goto_tasks(self, attempts: int = 5) -> bool:
        if not self.goto_morkovsk():
            self.log("✗ не удалось открыть «Морковск»")
            return False
        for _ in range(attempts):
            self.ui.refresh()
            if self.ui.has("ЗАДАНИЯ"):
                self.log("• список заданий открыт")
                return True
            if self.ui.tap_text("Задания", clickable=True, wait=5):
                self.log("• тап по плитке «Задания»")
                continue
            self.ui.scroll_down()
        self.ui.refresh()
        return self.ui.has("ЗАДАНИЯ")

    # -- ежедневный бонус (модалка) --
    BONUS_CLOSE = (0.957, 0.077)          # крестик модалки (1080×2400 → 1033,184)

    def claim_bonus_modal(self, img=None) -> str:
        """Забрать бонус из модалки «ЕЖЕДНЕВНЫЕ МОРКОВКИ».

        Модалка рисуется на canvas — в a11y её обычно нет, поэтому кнопку
        ищем OCR-ом. После нажатия модалка показывает итог («Новые морковки
        через 23:34», «В ЛУКОШКО») и её надо закрыть, иначе она перекрывает
        главную и навигация считает экран непонятным.

        Возвращает: claimed | absent | dry | failed.
        """
        import carrotcity_ocr as ocr

        img = img or screenshot()
        btn = None
        if not self.ui.stale:
            node = self.ui.find_label("забрать", min_h=40)
            if node:
                btn = {"x": node.center[0], "y": node.center[1], "src": "a11y"}
        if btn is None and bonus_modal_on(img):
            top = int(img.height * 0.40)
            crop = img.crop((0, top, img.width, img.height))
            line = None
            # Надпись может быть белой на цветной кнопке — тогда её читает
            # только узкая полоса с бинаризацией (как «ЗАБРАТЬ» в карточке
            # заданий). 1 декабря модалка нашлась, а кнопка — нет: бонус
            # забрали карточкой, но навигация потратила цикл «закрыл-открыл».
            for psm, up, th in ((6, 2, None), (7, 4, 150)):
                line = next((l for l in ocr.ocr_lines(crop, psm=psm, upscale=up, threshold=th)
                             if "забрать" in flat_label(l.text)), None)
                if line is not None:
                    break
            if line is not None:
                btn = {"x": line.cx, "y": line.cy + top, "src": "ocr"}
            else:
                self.log("• в модалке бонуса не читается «ЗАБРАТЬ» — закрываю, "
                         "бонус доберу из карточки в заданиях")
                self.close_bonus_modal()
                return "absent"
        if btn is None:
            return "absent"

        self.log(f"• ежедневный бонус: жму «ЗАБРАТЬ» @ ({btn['x']},{btn['y']}, {btn['src']})")
        if self.dry_run:
            return "dry"
        self.ui.tap(btn["x"], btn["y"], wait=2.5)
        self.dismiss_bonus_result()
        return "claimed"

    def dismiss_bonus_result(self) -> bool:
        """Закрыть модалку после получения бонуса (она перекрывает главную).

        Признак результата не только «ЕЖЕДНЕВНЫЕ МОРКОВКИ»: после нажатия там
        бывает «Новые морковки через …» и «В ЛУКОШКО». Поэтому ориентир —
        видна ли под модалкой главная игры (плитки).
        """
        if self.is_game_home():
            return False
        self.log("• закрываю модалку бонуса")
        self.ui.back(wait=1.8)
        if not self.is_game_home():
            x, y = int(self.ui.w * self.BONUS_CLOSE[0]), int(self.ui.h * self.BONUS_CLOSE[1])
            self.log(f"• модалка не ушла — жму крестик ({x},{y})")
            self.ui.tap(x, y, wait=1.5)
        return True

    def close_bonus_modal(self) -> bool:
        """Закрыть модалку бонуса (BACK, при необходимости — крестик)."""
        if not bonus_modal_on(screenshot()):
            return False
        self.log("• закрываю модалку бонуса")
        self.ui.back(wait=1.5)
        if bonus_modal_on(screenshot()):
            x, y = int(self.ui.w * self.BONUS_CLOSE[0]), int(self.ui.h * self.BONUS_CLOSE[1])
            self.ui.tap(x, y, wait=1.5)
        return True

    # -- задания --
    def claim_daily_bonus(self) -> bool:
        """Ежедневный бонус: кнопка ЗАБРАТЬ в карточке «Заходите каждый день»."""
        if not self.goto_tasks():
            return False
        for _ in range(6):
            self.ui.refresh()
            collect = self.ui.find_button("Забрать") or self.ui.find_button("ЗАБРАТЬ")
            if collect:
                self.log(f"• жму «ЗАБРАТЬ» (ежедневный бонус) в ({collect.center})")
                if not self.dry_run:
                    self.ui.tap_node(collect, wait=4)
                return True
            if self.ui.find(DAILY_TASK):
                self.log("• карточка бонуса уже без кнопки — вероятно, уже забрано")
                return False
            self.ui.scroll_down()
        return False

    def _open_visit_task(self) -> bool:
        """Открыть первое задание «Посетите раздел …» из списка «Активные»."""
        for _ in range(4):
            self.ui.refresh()
            cards = [
                n
                for n in self.ui.nodes
                if n.visible and VISIT_TASK.lower() in n.text.lower()
            ]
            if cards:
                card = min(cards, key=lambda n: n.y1)
                self.log(f"• задание: {card.text[:60]!r}")
                if not self.dry_run:
                    self.ui.tap_node(card, wait=4)
                return True
            if self.ui.has("ЗАДАНИЯ") and self.ui.find("Активные"):
                self.ui.tap_text("Активные", clickable=True, wait=3)
                continue
            self.ui.scroll_down()
        self.log("• заданий «Посетите …» не найдено")
        return False

    def _do_visit(self) -> bool:
        """В открытом листе задания нажать «ПОСЕТИТЬ РАЗДЕЛ» и вернуться назад."""
        self.ui.refresh()
        btn = self.ui.find_button("ПОСЕТИТЬ РАЗДЕЛ") or self.ui.find_button("Посетить раздел")
        if not btn:
            self.log("• кнопки «ПОСЕТИТЬ РАЗДЕЛ» нет")
            return False
        if self.dry_run:
            self.log(f"• [dry-run] нажал бы «ПОСЕТИТЬ РАЗДЕЛ» ({btn.center})")
            return True
        self.ui.tap_node(btn, wait=6)          # открывается подборка товаров
        self.ui.back(wait=3)                    # назад в список заданий
        return True

    def do_visit_tasks(self, limit: int = 10) -> int:
        """Выполнить все задания «Посетите раздел …» (без покупок)."""
        if not self.goto_tasks():
            return 0
        done = 0
        for _ in range(limit):
            if not self._open_visit_task():
                break
            if not self._do_visit():
                self.ui.back(wait=2)
                break
            done += 1
            self.ui.refresh()
        self.log(f"• выполнено заданий «Посетите»: {done}")
        return done

    # -- лукошко --
    def spin(self, max_spins: int = 10, min_keep: int = 0) -> list[str]:
        """Крутить Лукошко. Первый спин в сутки бесплатный, дальше по 7 морковок."""
        if not self.goto_lukoshko():
            return []
        prizes: list[str] = []
        state = load_state()
        free_used = state.get("free_spin_used_on") == today()

        for i in range(1, max_spins + 1):
            self.ui.wake()
            self.ui.wait_settled()
            self.ui.refresh()

            bal = self.ui.balance()
            btn = self.ui.find_button("ПОЙМАТЬ", startswith=True)
            if not btn:
                self.log("• кнопки «ПОЙМАТЬ» нет — спины закончились")
                break

            digits = re.findall(r"\d+", btn.text)
            cost = int(digits[-1]) if digits else 0
            self.log(f"• спин #{i}: «{btn.text}», цена {cost} 🥕, баланс {bal}")

            if cost == 0:
                if free_used and not self.dry_run:
                    self.log("• бесплатный спин уже использован сегодня — стоп")
                    break
            elif bal is not None and bal - cost < min_keep:
                self.log(f"• не хватает морковок (нужно {cost}, есть {bal}) — стоп")
                break

            if self.dry_run:
                self.log("• [dry-run] спин не выполняется")
                break

            self.ui.tap_node(btn, wait=5)
            self.ui.wait_settled()
            self.ui.refresh()

            if cost == 0:
                state["free_spin_used_on"] = today()
                save_state(state)

            prize = self._read_prize()
            prizes.append(prize)
            self.log(f"   выпало: {prize}")

        return prizes

    def spin_vision(self, max_spins: int = 10, dry_run: bool = False) -> int:
        """Крутить Лукошко, находя кнопку по цвету (не требует uiautomator).

        На экране игры uiautomator часто не может получить «idle state»
        (тикает таймер, анимированное колесо), поэтому основной путь —
        визуальный: ищем самую большую жёлтую кнопку в нижней половине экрана.
        """
        spins = 0
        for i in range(1, max_spins + 1):
            self.ui.wake()
            img = screenshot()
            hit = find_yellow_button(img)
            if not hit:
                self.log("• жёлтой кнопки нет — спины/морковки закончились")
                break
            cx, cy, hgt = hit
            self.log(f"• спин #{i}: кнопка в ({cx},{cy}), высота {hgt}px")
            if dry_run:
                self.log("• [dry-run] не нажимаю")
                break
            self.ui.tap(cx, cy, wait=4)
            wait_screen_stable(self.ui)
            spins += 1
            # после приза экран может вернуться в исходный — просто продолжаем
        return spins

    def _read_prize(self) -> str:
        skip = {
            "Морковск",
            "ЛУКОШКО С ПРИЗАМИ",
            "ПОДРОБНЕЕ О ПРИЗЕ",
            "Бесплатный приз можно поймать через",
        }
        titles = [
            n.text
            for n in self.ui.nodes
            if n.visible and len(n.text) > 6 and n.text not in skip and not n.text.startswith("ПОЙМАТЬ")
        ]
        return " | ".join(titles[:3]) or "?"

    # -- прочее --
    def status(self) -> None:
        self.ui.wake()
        self.ui.refresh()
        print(f"экран: {'x'.join(map(str, (self.ui.w, self.ui.h)))}")
        if self.ui.has(MORKOVSK_TITLE):
            print("контекст: Морковск")
        if self.ui.has(LUKOSHKO_TITLE):
            print("контекст: Лукошко с призами")
        if self.ui.has("ЗАДАНИЯ"):
            print("контекст: Задания")
        bal = self.ui.balance()
        print(f"баланс морковок: {bal if bal is not None else 'не виден на этом экране'}")
        if self.ui.spinning:
            print("колесо: крутится")
        btn = self.ui.find_button("ПОЙМАТЬ", startswith=True)
        if btn:
            print(f"кнопка: «{btn.text}» {btn.center}")
        texts = [n.text for n in self.ui.nodes if n.visible and len(n.text) > 5][:8]
        print("тексты на экране: " + " | ".join(t[:32] for t in texts))


# --- состояние --------------------------------------------------------------


def today() -> str:
    return time.strftime("%Y-%m-%d")


def load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)


# --- cli --------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Короткий CLI: тонкая обёртка над актуальными скриптами из scripts/.

    Сами сценарии живут в scripts/daily.py / visit_tasks.py / spin_lukoshko.py:
    старые методы класса (`claim_daily_bonus`, `do_visit_tasks`, `spin`, …) —
    это код первых дней (a11y и координаты), он оставлен только как история.
    """
    ap = argparse.ArgumentParser(description="Автоматизация игры «Морковск» в Ozon")
    ap.add_argument("command", choices=["status", "nav", "tasks", "spin", "all"])
    ap.add_argument("--max-spins", type=int, default=30, help="максимум спинов Лукошка")
    ap.add_argument("--max-tasks", type=int, default=10, help="максимум заданий «Посетите»")
    ap.add_argument("--dry-run", action="store_true", help="только показать, что будет сделано")
    args = ap.parse_args(argv)

    if not devices():
        print("✗ adb не видит телефон. Проверьте кабель, отладку по USB и `adb devices`.")
        return 2

    if args.command == "status":
        CarrotCity(dry_run=True).status()
        return 0

    here = os.path.dirname(os.path.abspath(__file__))

    def run_script(name: str, *extra: str) -> int:
        cmd = [sys.executable, os.path.join(here, "scripts", name), *extra]
        return subprocess.call(cmd)

    if args.command == "nav":
        game = CarrotCity(dry_run=True)
        if not game.goto_morkovsk():
            print("✗ не смог сам открыть «Морковск»")
            return 1
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "spin_lukoshko", os.path.join(here, "scripts", "spin_lukoshko.py"))
        spins = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(spins)
        if spins.ensure_lukoshko(game):
            print("✓ экран Лукошка открыт")
            return 0
        print("✗ не смог открыть «Лукошко с призами»")
        return 1

    if args.command == "tasks":
        return run_script("visit_tasks.py", "--max", str(args.max_tasks),
                          *([] if args.dry_run else ["--yes"]))

    if args.command == "spin":
        return run_script("spin_lukoshko.py", "--until-done",
                          "--max", str(args.max_spins),
                          *([] if args.dry_run else ["--yes"]))

    return run_script("daily.py", *([] if not args.dry_run else ["--plan"]))


if __name__ == "__main__":
    sys.exit(main())
