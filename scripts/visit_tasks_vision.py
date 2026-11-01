#!/usr/bin/env python3
"""Задания «Посетите раздел …» в «Морковске» (УСТАРЕЛО, см. visit_tasks.py).

⚠️ Оставлен как история (подход «иконка + NCC»). Не запускать:
фильтр по заголовку из a11y уже реализован в `scripts/visit_tasks.py`, там же
второй фильтр по надписи «ПОСЕТИТЬ РАЗДЕЛ» в листе задания и тесты.

⚠️ ВНИМАНИЕ. Первая версия этого скрипта тапала первую карточку списка без
проверки типа задания и зацикливалась, если первым в «Активных» стояло не
«Посетите раздел …» (например, «Добавьте любой товар в корзину»).
Поэтому теперь скрипт:
  * требует явного `--yes`, иначе только показывает план;
  * НЕ трогает карточку, если не может подтвердить, что это «Посетите раздел …»
    (классификатор иконки; если классификатор недоступен — выходит с ошибкой);
  * останавливается, если экран не меняется (сигнатура кадра) 3 итерации;
  * имеет жёсткий лимит итераций.

Требуется `numpy` для шаблонного матча иконки (эталон — `refs/visit_icon.png`).
Как получить эталон: вырезать иконку (синий навес + красная витрина) из
скриншота списка заданий, где карточки точно «Посетите…».
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from carrotcity import CarrotCity, find_yellow_button, screenshot  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF_ICON = os.path.join(ROOT, "refs", "visit_icon.png")

FIRST_CARD = (540, 1008)      # центр первой карточки в списке «Активные»
CARD_PITCH = 250              # шаг между карточками, px
ICON_X = (60, 200)            # столбец, где стоит иконка карточки
SECTION_MARKERS = ("искать в магазине", "каталог", "нравится", "бренд")


def signature(img) -> str:
    """Сигнатура экрана — для детекта «ничего не меняется»."""
    small = img.resize((32, 71))
    return hashlib.md5(small.tobytes()).hexdigest()


def icon_matcher():
    """Вернуть функцию (screenshot) -> bool: есть ли иконка задания «Посетите».

    Возвращает None, если нет numpy или эталона иконки.
    """
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return None
    if not os.path.exists(REF_ICON):
        return None

    ref = np.asarray(Image.open(REF_ICON).convert("L"), dtype="float32")
    rh, rw = ref.shape
    ref = ref - ref.mean()
    ref_norm = float((ref ** 2).sum() ** 0.5) or 1.0

    def match(img) -> bool:
        gray = np.asarray(img.convert("L"), dtype="float32")
        h, w = gray.shape
        x0, x1 = ICON_X
        for y in range(0, h - rh, 8):
            for x in range(x0, min(x1, w - rw), 8):
                patch = gray[y:y + rh, x:x + rw]
                p = patch - patch.mean()
                denom = float((p ** 2).sum() ** 0.5) or 1.0
                score = float((p * ref).sum()) / (denom * ref_norm)
                if score > 0.85:
                    return True
        return False

    return match


def in_section(ui) -> bool:
    ui.refresh()
    if ui.stale:
        return False
    low = ui.xml.lower()
    return any(m in low for m in SECTION_MARKERS) and "задания" not in low


def run(limit: int, apply: bool, verbose: bool = True) -> int:
    game = CarrotCity()
    match = icon_matcher()
    if match is None:
        print("✗ нет классификатора карточек (нужны numpy + refs/visit_icon.png).\n"
              "  Без него скрипт не имеет права тапать карточки — см. AGENTS.md §8.5.")
        return 2

    done = 0
    last_sig, same = None, 0
    for i in range(1, limit + 1):
        game.ui.wake()
        img = screenshot()
        sig = signature(img)
        same = same + 1 if sig == last_sig else 0
        last_sig = sig
        if same >= 3:
            print(f"[{i}] экран не меняется {same} итерации — стоп (защита от цикла)")
            break

        if not match(img):
            print(f"[{i}] карточек «Посетите раздел» не видно — стоп")
            break

        if not apply:
            print(f"[{i}] [dry-run] карточка «Посетите» найдена, тапнул бы {FIRST_CARD}")
            break

        print(f"[{i}] тапаю карточку {FIRST_CARD}")
        game.ui.tap(*FIRST_CARD, wait=4)
        hit = find_yellow_button(screenshot())
        if not hit:
            print(f"[{i}] лист задания не открылся (нет жёлтой кнопки) — стоп")
            break
        game.ui.tap(hit[0], hit[1], wait=6)
        time.sleep(1)
        ok = in_section(game.ui)
        print(f"[{i}] раздел открылся: {'да' if ok else 'НЕ подтверждён'}")
        game.ui.back(wait=4)
        if ok:
            done += 1
        else:
            print(f"[{i}] без подтверждения — останавливаюсь, чтобы не зациклиться")
            break

    print(f"итого заданий выполнено: {done}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=6)
    ap.add_argument("--yes", action="store_true", help="реально выполнять (иначе только показать план)")
    args = ap.parse_args()
    return run(limit=args.limit, apply=args.yes)


if __name__ == "__main__":
    sys.exit(main())
