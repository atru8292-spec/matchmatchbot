"""Включить бота с границей запуска (решение владелицы 2026-10-26).

    venv/bin/python -m scripts.go_live            # сухой прогон (по умолчанию): ничего не пишет и не шлёт
    venv/bin/python -m scripts.go_live --commit   # bot_paused = 0 и bot_live_since = сейчас одной
                                                  # транзакцией, затем список Ане и Арине (один раз)

Бот не ответит ни на что, что пришло раньше bot_live_since (время по Wazzup). Кто писал до включения
и остался без ответа, — в списке Ане и Арине: числа, дни и кнопки «Карточка», без имён, телефонов и
текстов. Сухой прогон печатает то же самое числами.
"""
from __future__ import annotations

import argparse
import asyncio
import sys

sys.path.insert(0, ".")

import db  # noqa: E402
import golive  # noqa: E402


def _print_plan(p: dict) -> None:
    res = p["resumen"]
    print(f"bot_paused сейчас: {p['bot_paused']}")
    print(f"bot_live_since сейчас: {p['live_since_actual'] or '—'}")
    print(f"новая граница (UTC): {p['live_since_nuevo'].isoformat()}")
    print(f"начало паузы (для списка): {p['pause_from'].isoformat() if p['pause_from'] else '— (30 дней до границы)'}")
    print(f"в список: {res['total']} лид(ов), {res['mensajes']} входящих, в ручном режиме {res['manual']}")
    for d, n in res["por_dia"]:
        print(f"  {d}: {n}")
    print(f"кнопок «Карточка»: {min(res['total'], golive.MAX_BOTONES)}"
          + (f", ссылка на CRM для остальных {res['total'] - golive.MAX_BOTONES}"
             if res["total"] > golive.MAX_BOTONES else ""))
    print("--- текст списка ---")
    print(golive.texto(res))


async def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="только показать (по умолчанию)")
    g.add_argument("--commit", action="store_true", help="включить бота и отправить список")
    args = ap.parse_args(argv)
    await db.init_pool()
    try:
        p = await golive.plan()
        _print_plan(p)
        if not args.commit:
            print("\nСухой прогон: ничего не записано и не отправлено. Включить: --commit")
            return 0
        if p["bot_paused"] != "1":
            print("\nБот уже не на паузе — граница не ставится (иначе новый список). Ничего не сделано.")
            return 1
        live = await golive.activar("scripts/go_live.py")
        if live is None:
            print("\nБот уже включён (кто-то включил параллельно) — ничего не сделано.")
            return 1
        print(f"\nВключено: bot_paused = 0, bot_live_since = {live.isoformat()}. Список отправлен "
              "(при сбое отправки его повторит планировщик, раз в час).")
        return 0
    finally:
        await db.close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
