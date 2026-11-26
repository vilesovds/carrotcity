#!/usr/bin/env python3
"""Один полный прогон «Морковска» — без участия человека.

Порядок:
  1) навигация: поднять Ozon и открыть игру «Морковск»;
  2) ежедневный бонус: модалка «ЕЖЕДНЕВНЫЕ МОРКОВКИ» → «ЗАБРАТЬ»;
  3) задания «Посетите раздел …» (без покупок);
  4) спины в «Лукошке»: бесплатный + платные, пока есть морковки и попытки;
  5) итог: сколько заданий сделано, сколько спинов, баланс.

Ничего не спрашивает и не ждёт подтверждений (правило из AGENTS §15).

Запуск:
    ./.venv/bin/python scripts/daily.py             # боевой прогон
    ./.venv/bin/python scripts/daily.py --plan      # ничего не нажимать
    ./.venv/bin/python scripts/daily.py --only tasks
    ./.venv/bin/python scripts/daily.py --max-tasks 5 --max-spins 30

Лог пишется в logs/daily-YYYY-MM-DD.log (папка в .gitignore).
Расписание (по желанию, после 00:05 MSK):
    5 0 * * * cd /home/dmitry/git/carrotcity && ./.venv/bin/python scripts/daily.py >> logs/cron.log 2>&1
"""

from __future__ import annotations

import argparse
import atexit
import os
import sys
import time
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from carrotcity import (CarrotCity, QuietNotifications,  # noqa: E402
                        load_state, save_state)

LOG_DIR = os.path.join(ROOT, "logs")


class Tee:
    """Печатать в консоль и в файл одновременно."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, data: str) -> None:
        for s in self.streams:
            s.write(data)
            s.flush()

    def flush(self) -> None:
        for s in self.streams:
            s.flush()


def open_log() -> tuple[object, str]:
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, f"daily-{datetime.now():%Y-%m-%d}.log")
    return open(path, "a", encoding="utf-8"), path


def stage(name: str, fn) -> bool:
    """Выполнить этап так, чтобы его падение не ломало остальные."""
    print(f"\n=== {name} ===")
    t0 = time.time()
    try:
        ok = fn()
    except Exception:                                    # noqa: BLE001
        print(f"✗ этап «{name}» упал:\n{traceback.format_exc()}")
        return False
    print(f"=== {name}: {'ok' if ok else 'проблема'} ({time.time() - t0:.0f} с) ===")
    return bool(ok)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", action="store_true", help="ничего не нажимать (dry-run)")
    ap.add_argument("--only", choices=["bonus", "tasks", "spins"], help="только один этап")
    ap.add_argument("--max-tasks", type=int, default=10, help="максимум заданий за прогон")
    ap.add_argument("--max-spins", type=int, default=30, help="максимум спинов за прогон")
    ap.add_argument("--no-log", action="store_true", help="не писать файл лога")
    args = ap.parse_args()

    apply = not args.plan
    logf, path = (None, "") if args.no_log else open_log()
    out = sys.stdout
    if logf:
        sys.stdout = Tee(out, logf)

    print(f"\n########## daily {datetime.now():%Y-%m-%d %H:%M:%S} "
          f"({'план' if not apply else 'боевой прогон'}) ##########")
    if logf:
        print(f"лог: {path}")

    import spin_lukoshko as spins
    import visit_tasks as tasks

    # Без всплывающих уведомлений: heads-up перекрывает шапку и перехватывает
    # тапы (10 ноября «дёргалась шторка» при прокрутке заданий).
    quiet = QuietNotifications()
    quiet.__enter__()
    if quiet.changed:
        atexit.register(quiet.__exit__)     # вернуть режим даже при падении
        print("• уведомления: включён тихий режим (шторка не всплывёт)")

    game = CarrotCity(dry_run=not apply, verbose=True)
    results: dict[str, bool] = {}
    balances: list[int] = []

    def remember_balance() -> None:
        try:
            game.ui.refresh(retries=1)
            bal = game.ui.balance()
            if bal is not None:
                balances.append(bal)
                print(f"• баланс: {bal} 🥕")
        except Exception:                                # noqa: BLE001
            pass

    # 1) навигация
    def navigate() -> bool:
        ok = game.goto_morkovsk()
        if ok:
            remember_balance()
        return ok

    results["навигация"] = stage("навигация", navigate)

    # 2) бонус
    if args.only in (None, "bonus"):
        def bonus() -> bool:
            res = game.claim_bonus_modal()
            if res == "absent":
                # модалка не появилась — бонус, возможно, в карточке списка заданий
                res = tasks.claim_bonus_card(game, apply=apply)
            print(f"• ежедневный бонус: {res}")
            return res in ("claimed", "absent")
        results["бонус"] = stage("бонус", bonus)

    # 3) задания
    if args.only in (None, "tasks"):
        results["задания"] = stage(
            "задания",
            lambda: tasks.run(max_tasks=args.max_tasks, apply=apply) == 0,
        )

    # 4) спины
    if args.only in (None, "spins"):
        results["спины"] = stage(
            "спины",
            lambda: spins.run(max_spins=args.max_spins, budget=None, apply=apply,
                              until_done=True) == 0,
        )

    # 5) итог: баланс виден только на главной игры (не критично, если не вышло)
    try:
        game.goto_morkovsk(attempts=4)
    except Exception:                                    # noqa: BLE001
        print("• баланс прочитать не удалось (игра не открылась)")
    bal = None
    # a11y на игровых экранах то дампится, то нет, а OCR иногда попадает на
    # недорисованную шапку — поэтому 2–3 попытки с паузой (26 ноября итог
    # печатал «не виден на этом экране», хотя баланс был на экране).
    for _ in range(3):
        try:
            bal = game.ui.balance() if not game.ui.stale else None
            if bal is None:
                bal = game.ui.balance_ocr()
        except Exception:                                # noqa: BLE001
            bal = None
        if bal is not None:
            break
        time.sleep(1.5)
    print("\n=== ИТОГ ===")
    for name, ok in results.items():
        print(f"  {'✓' if ok else '✗'} {name}")
    if bal is None and balances:
        bal = balances[-1]
        note = " (последнее известное)"
    else:
        note = ""
    if bal is not None:
        # реальный баланс вместо локальной оценки спин-скрипта (8 ноября:
        # в state было 25, а на экране 73)
        try:
            st = load_state()
            st["balance"] = bal
            save_state(st)
        except Exception:                                # noqa: BLE001
            pass
    print(f"  баланс морковок: {bal if bal is not None else 'не виден на этом экране'}{note}")
    print(f"########## конец {datetime.now():%H:%M:%S} ##########\n")

    if logf:
        sys.stdout = out
        logf.close()
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
