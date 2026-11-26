"""Решения владелицы 2026-11-26 по фактам ивента.

1. Места: app_settings event_seats_available = 1 — на «¿hay lugares?» бот отвечает сам («si, claro! todavia
   hay lugares»), а не зовёт Аню.
2. Возраст девушек на ивенте: «entre 30 y 45 años» (было «entre 29 y 50»; так пишет Аня).
3. Канкун: звать всех, где бы ни жил («они же могут прилететь») — event_city без «si no está en Cancún».

Только если текущий текст ровно ожидаемый; бэкап в docs/backups/. Кэш знаний — 60 с, рестарт не нужен.

    venv/bin/python -m scripts.patch_facts_2026_11_26            # сухой прогон
    venv/bin/python -m scripts.patch_facts_2026_11_26 --force    # запись
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

import db  # noqa: E402
from scripts.patch_event_cancun_2026_12 import FACTS, UPDATED_BY  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEXTOS = {
    "event_women_ages": ("Las mujeres que vienen al evento tienen entre 29 y 50 años.",
                         "Las mujeres que vienen al evento tienen entre 30 y 45 años."),
    "event_city": ("El próximo evento es en Cancún. Si el cliente no está en Cancún o no puede ir, "
                   "el siguiente evento es en enero en CDMX.",
                   FACTS["event_city"][1][0]),
}


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    await db.init_pool()
    try:
        pool = db._get_pool()
        rows = {r["id"]: r for r in await pool.fetch(
            "SELECT id, contenido_es, updated_by, updated_at FROM knowledge WHERE id = ANY($1::text[])", list(TEXTOS))}
        cambios = {}
        for fid, (viejo, nuevo) in TEXTOS.items():
            actual = (rows.get(fid) or {}).get("contenido_es")
            if actual is None:
                print(f"ОШИБКА: {fid}: записи нет"); return 1
            if actual.strip() == nuevo:
                print(f"{fid}: уже так"); continue
            if actual.strip() != viejo:
                print(f"ОШИБКА: {fid}: текст не тот, что ожидали: {actual[:90]!r}"); return 1
            cambios[fid] = nuevo
            print(f"{fid}:\n  было:   {actual}\n  станет: {nuevo}")
        seats = (await db.get_settings(["event_seats_available"])).get("event_seats_available")
        print(f"event_seats_available: {seats!r} → '1'")
        if not args.force:
            print("Сухой прогон: ничего не записано. Для записи: --force"); return 0
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = ROOT / "docs" / "backups" / f"facts_2026_11_26_before_{stamp}.json"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(json.dumps({"knowledge": [{k: str(v) if v is not None else None for k, v in dict(r).items()}
                                                    for r in rows.values()],
                                      "event_seats_available": seats}, ensure_ascii=False, indent=1))
        print("Бэкап:", backup)
        async with pool.acquire() as conn:
            async with conn.transaction():
                for fid, nuevo in cambios.items():
                    await conn.execute("UPDATE knowledge SET contenido_es = $2, updated_by = $3, updated_at = now() "
                                       "WHERE id = $1", fid, nuevo, UPDATED_BY if fid == "event_city" else
                                       "patch_facts_2026_11_26")
        await db.set_setting("event_seats_available", "1")
        print(f"Записано: {len(cambios)} фактов + event_seats_available=1")
    finally:
        await db.close_pool()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
