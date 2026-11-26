"""Дневной бюджет на платные тесты (smoke_test, replay_eval) — решение владелицы 2026-11-26:
«не трать много, ставь лимиты и отслеживай» (тесты съели баланс OpenAI, ключ общий с рабочим ботом).

Счётчик за сутки по Мехико: app_settings counter:test_cost_usd:<дата>. Лимит: app_settings
test_daily_limit_usd (по умолчанию 1.0 $). Перед прогоном — check(оценка): если остатка не хватает,
прогон не стартует. После — spend(сумма).

    venv/bin/python -m scripts.test_budget        # сколько потрачено сегодня и сколько осталось
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

import db  # noqa: E402

COUNTER = "test_cost_usd"
LIMIT_KEY = "test_daily_limit_usd"
DEFAULT_LIMIT = 1.0


async def limit() -> float:
    raw = (await db.get_settings([LIMIT_KEY])).get(LIMIT_KEY)
    try:
        return float(raw) if raw not in (None, "") else DEFAULT_LIMIT
    except ValueError:
        return DEFAULT_LIMIT


async def spent() -> float:
    return await db.get_daily_amount(COUNTER)


async def check(estimate: float) -> None:
    """Не хватает остатка на оценку — SystemExit с понятным текстом (прогон не стартует)."""
    lim, sp = await limit(), await spent()
    if sp + estimate > lim:
        raise SystemExit(f"⛔ бюджет тестов на сегодня: потрачено ${sp:.2f} из ${lim:.2f}, прогон стоит ~${estimate:.2f} — "
                         f"не запускаю (поднять лимит: app_settings {LIMIT_KEY})")
    print(f"бюджет тестов: потрачено ${sp:.2f} из ${lim:.2f}, этот прогон ~${estimate:.2f}")


async def spend(amount: float) -> None:
    await db.add_daily_amount(COUNTER, round(float(amount), 4))
    print(f"бюджет тестов: +${amount:.3f}, всего сегодня ${await spent():.2f} из ${await limit():.2f}")


async def _main() -> int:
    await db.init_pool()
    try:
        print(f"тесты сегодня: ${await spent():.2f} из ${await limit():.2f}")
    finally:
        await db.close_pool()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
