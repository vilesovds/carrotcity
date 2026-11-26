#!/usr/bin/env python3
"""Тесты навигации в игру без телефона (6 ноября 2026).

Главный баг, который они стерегут: скрипт тапал слепую координату
(540,1008) «карточка Джекпот». На главной Ozon в этой точке лежит плитка
«Билеты / Ozon и отели» → открывался Ozon Travel, а не «Морковск».
Причина: главная Ozon определялась как профиль по слову «покупки»
(реклама «деньги на покупки»).

Запуск: ./.venv/bin/python scripts/test_nav.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image                                    # noqa: E402

import carrotcity_ocr                                     # noqa: E402
from carrotcity import CarrotCity, bonus_modal_on, ocr_norm, promo_banner   # noqa: E402
from carrotcity_ocr import OcrLine                            # noqa: E402

W, H = 1080, 2400


def fake_screen(lines):
    """Подменяет OCR: возвращает заданные строки (cy — в пикселях экрана)."""
    def _fake(img, psm=6, **kw):
        top = 0
        # понять, какая полоса запрошена, по размеру картинки нельзя —
        # поэтому отдаём строки, чей cy попал в запрошенный кроп нельзя.
        return [l for l in lines if _inside(img, l)]
    carrotcity_ocr.ocr_best = _fake
    carrotcity_ocr.ocr_lines = _fake          # promo_banner читает одним проходом
    return _fake


def _inside(img, line):
    """Грубо: строки отдаём все — фильтрация по полосам нам не важна."""
    return True


def line(text, cy, x=50, h=40):
    return OcrLine(text=text, conf=90.0, x1=x, y1=cy - h // 2,
                   x2=x + 300, y2=cy + h // 2)


def screen():
    return Image.new("RGB", (W, H), (255, 255, 255))


def check(name, got, want):
    ok = got == want
    print(f"{'ok' if ok else 'FAIL'}: {name}"
          + ("" if ok else f"  (получено {got!r}, нужно {want!r})"))
    return ok


def main() -> int:
    res = []
    cc = CarrotCity(verbose=False)
    cc.ui._nodes = []            # a11y «пуст» — как на игровых экранах

    # 1. Главная Ozon с рекламой «деньги на покупки» — НЕ профиль.
    fake_screen([
        line("Пункт Ozon", 120),
        line("Искать на Ozon", 279),
        line("деньги на покупки", 900),
        line("Билеты", 1002, x=443),
        line("Ozon и отели", 1048, x=440),
    ])
    res.append(check("главная Ozon → ozon_home (а не profile)",
                     cc.screen_kind(screen()), "ozon_home"))
    res.append(check("на главной Ozon нет точки входа в игру",
                     cc.game_entry_point(screen()), None))

    # 2. Профиль с карточкой «Джекпот» — вход ищется по тексту карточки.
    fake_screen([
        line("В службе доставки", 638),
        line("Джекпот 15млнР", 931),
        line("За билетами! Остаётся 3 дня", 1015),
        line("YuacTBOBaTb", 1102),          # OCR читает латиницей
    ])
    res.append(check("профиль → profile", cc.screen_kind(screen()), "profile"))
    res.append(check("точка входа — кнопка «Участвовать» в карточке",
                     cc.game_entry_point(screen()), (200, 1102)))

    # 3. «Джекпот» в шапке (не карточка) игнорируется.
    fake_screen([
        line("Морковск", 100),
        line("Джекпот", 120),
        line("Финансы", 1288),
    ])
    res.append(check("«Джекпот» в шапке — не точка входа",
                     cc.game_entry_point(screen()), None))

    # 4. Модалка бонуса с обрезанным OCR заголовком.
    fake_screen([
        line("невные-", 356, h=128),
        line("орковки", 465, h=140),
        line("заходите в морковск каждый день", 623),
        line("и забирайте бесплатные морковки", 675),
    ])
    res.append(check("модалка «ЕЖЕДНЕВНЫЕ МОРКОВКИ» распознаётся",
                     bonus_modal_on(screen()), True))

    # 5. На профиле и главной Ozon модалки бонуса нет.
    fake_screen([
        line("Пункт Ozon", 120),
        line("Искать на Ozon", 279),
        line("деньги на покупки", 900),
    ])
    res.append(check("на главной Ozon модалки бонуса нет",
                     bonus_modal_on(screen()), False))

    # 6. Тупиковый экран «ПОПЫТКИ ЗАКОНЧИЛИСЬ»: выход — ссылка «Морковск».
    fake_screen([line("морковск", 94), line("попытки на", 326),
                 line("сегодня", 518), line("закончились", 602)])
    res.append(check("ссылка «Морковск» в шапке находится по OCR",
                     cc.ui.header_home_point(screen()), (200, 190)))

    # 6b. Нормализация латинских двойников: «Участвовать» находится.
    res.append(check("ocr_norm находит «участвовать» в «YuacTBOBaTb»",
                     "участв" in ocr_norm("YuacTBOBaTb"), True))

    # 7. Страница товара Ozon — чужой экран (BACK), не профиль.
    fake_screen([
        line("Съемник оболочки кабелей", 1260),
        line("В корзину", 2005),
        line("Доставим послезавтра", 2064),
    ])
    res.append(check("страница товара → foreign",
                     cc.screen_kind(screen()), "foreign"))

    # 8. Рекламная шторка Ozon Банка (17 ноября ломала навигацию, видео 15.11).
    # Тексты с живого кадра: «350 морковок от Ozon», «платите любую покупку»,
    # «За покупками» — шторка занимает нижнюю половину экрана.
    fake_screen([
        line("ozon банк", 1133),
        line("350 морковок от Ozon", 1584),
        line("платите любую покупку вне Ozon", 1819),
        line("бecплатной картой и получите морковки", 1870),
        line("За покупками", 2160),
    ])
    res.append(check("рекламная шторка → promo",
                     cc.screen_kind(screen()), "promo"))
    res.append(check("promo_banner видит шторку", promo_banner(screen()), True))

    # 8b. Игровой экран Лукошка не считается шторкой.
    fake_screen([
        line("Морковск", 134),
        line("ЛУКОШКО С ПРИЗАМИ", 254),
        line("ПОЙМАТЬ ЗА 7", 1990),
        line("Бесплатный приз можно поймать через", 2142),
    ])
    res.append(check("игра не путается со шторкой",
                     promo_banner(screen()), False))

    # 9. Вкладка «Мой Ozon» ищется по прочитанному тексту, а не по координате.
    # 20 ноября слепой тап (987,2193) попал в рекламную шторку Ozon Банка.
    # fake_screen не учитывает кропы, поэтому проверяем сам факт находки:
    # нет прочитанной подписи → None (и тогда слепой тап не делается).
    fake_screen([line("Мой Ozon", 2194, x=901, h=60)])
    res.append(check("подпись «Мой Ozon» читается в полосе навигации",
                     cc.nav_tab_point(screen()) is not None, True))
    fake_screen([line("Пункт Ozon", 120), line("Искать на Ozon", 279)])
    res.append(check("нет подписи вкладки → None (слепой тап не делаем)",
                     cc.nav_tab_point(screen()), None))

    # 10. Частично прочитанная шторка (21 ноября: на экране была, но старая
    # проверка требовала ≥ 2 признака и её пропускала).
    fake_screen([line("350 морковок от Ozon", 1584)])
    res.append(check("шторка, прочитанная частично → promo",
                     cc.screen_kind(screen()), "promo"))
    res.append(check("одного признака хватает (promo_banner)",
                     promo_banner(screen()), True))
    # 10b. Экран заданий игры с вкладкой «За покупками» — НЕ реклама.
    fake_screen([line("Морковск", 100), line("Активные Выполненные Архив", 757),
                 line("За покупками", 700), line("5 морковок", 940)])
    res.append(check("игра с вкладкой «За покупками» — не реклама",
                     promo_banner(screen()), False))

    # 11. Точка вкладки «Мой Ozon»: сначала a11y-узел, иначе OCR подписи;
    # если ничего не прочиталось — None (слепой тап не делается, 20 ноября
    # такой тап попал в рекламу).
    cc.ui._nodes = []
    fake_screen([line("Мой Ozon", 2194, x=901, h=60)])
    res.append(check("точка вкладки находится (a11y пуст → OCR)",
                     cc.ozon_profile_tab_point(screen()) is not None, True))
    fake_screen([line("Трафарет для BGA XZZ", 2100), line("Профессиональный", 2150)])
    res.append(check("подпись вкладки не читается → None (без слепого тапа)",
                     cc.ozon_profile_tab_point(screen()), None))

    print()
    print("все тесты прошли" if all(res) else "ЕСТЬ ПАДЕНИЯ")
    return 0 if all(res) else 1


if __name__ == "__main__":
    sys.exit(main())
