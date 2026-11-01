#!/usr/bin/env python3
"""Выполнить задания «Посетите раздел …» в «Морковске» через зрение.

Когда uiautomator не отдаёт дерево (экран игры — canvas), работаем так:
  * наличие большой жёлтой кнопки = открыт лист задания («ПОСЕТИТЬ РАЗДЕЛ»);
  * отсутствие жёлтой кнопки = мы в списке заданий → тапаем первую карточку;
  * раздел магазина распознаём по нативному дереву («Искать в Магазине»,
    «Каталог», «Нравится» — это уже обычные экраны Ozon).

Скриншоты НЕ печатаются в консоль и не сохраняются (защита от раздувания
контекста агента) — только числа и текстовые статусы.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from carrotcity import CarrotCity, find_yellow_button, screenshot  # noqa: E402

FIRST_CARD = (540, 1008)          # центр первой карточки в списке «Активные»
SECTION_MARKERS = ("искать в магазине", "каталог", "нравится", "бренд")


def in_section(ui) -> bool:
    ui.refresh()
    if ui.stale:
        return False
    low = ui.xml.lower()
    return any(m in low for m in SECTION_MARKERS) and "задания" not in low


def run(limit: int = 10, verbose: bool = True) -> int:
    game = CarrotCity()
    done = 0

    for i in range(1, limit + 1):
        game.ui.wake()

        # 1) если открыт лист задания — сразу жмём «ПОСЕТИТЬ РАЗДЕЛ»
        hit = find_yellow_button(screenshot())
        if hit:
            if verbose:
                print(f"[{i}] лист задания, кнопка в ({hit[0]},{hit[1]}) → жму")
            game.ui.tap(hit[0], hit[1], wait=6)
        else:
            if verbose:
                print(f"[{i}] тапаю первую карточку задания {FIRST_CARD}")
            game.ui.tap(*FIRST_CARD, wait=4)
            hit = find_yellow_button(screenshot())
            if not hit:
                if verbose:
                    print(f"[{i}] жёлтой кнопки нет — заданий «Посетите» больше нет")
                break
            if verbose:
                print(f"[{i}] лист задания, кнопка в ({hit[0]},{hit[1]}) → жму")
            game.ui.tap(hit[0], hit[1], wait=6)

        time.sleep(1)
        ok = in_section(game.ui)
        if verbose:
            print(f"[{i}] раздел открылся: {'да' if ok else 'НЕ подтверждён'}")
        if not ok:
            # всё равно возвращаемся: могли открыть подборку без нативных меток
            game.ui.back(wait=3)
            hit2 = find_yellow_button(screenshot())
            if not hit2:
                if verbose:
                    print(f"[{i}] после BACK не лист задания — возможно, вышли из раздела")
        game.ui.back(wait=4)
        done += 1

    if verbose:
        print(f"итого заданий выполнено: {done}")
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=10)
    args = ap.parse_args()
    run(limit=args.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
