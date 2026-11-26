"""Звонок агентства (подбор) — 45 минут вместо 30 (владелица 2026-11-26, план Риты).

В тексты, которые видит лид, правится только число: «30 minutos» → «45 minutos», «30 min» → «45 min».
Факты базы знаний (service_videocall, obj_videocall, agency_call_duration) и шаблоны сценариев
(legacy-путь: №14, №22, №45). Эмбеддинги не пересчитываются: у фактов они по cuando_usar, а его
не трогаем. Запись — только если в тексте ровно одно упоминание «30 min…»; бэкап в docs/backups/.
Кэш знаний — 60 с, рестарт не нужен.

    venv/bin/python -m scripts.patch_call_45_2026_11_26            # сухой прогон
    venv/bin/python -m scripts.patch_call_45_2026_11_26 --force    # запись
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

import db  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FACTS = ("service_videocall", "obj_videocall", "agency_call_duration")
SCENARIOS = (14, 22, 45)
_RX = re.compile(r"\b30(\s*min)")


def nuevo_texto(texto: str) -> str | None:
    """Чистая функция: текст с 45 вместо 30; None — если «30 min» не ровно одно (не трогаем)."""
    if len(_RX.findall(texto or "")) != 1:
        return None
    return _RX.sub(r"45\1", texto)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    await db.init_pool()
    try:
        pool = db._get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                kn = await conn.fetch("SELECT id, contenido_es FROM knowledge WHERE id = ANY($1::text[]) FOR UPDATE",
                                      list(FACTS))
                sc = await conn.fetch("SELECT id, template_es FROM scenarios WHERE id = ANY($1::int[]) FOR UPDATE",
                                      list(SCENARIOS))
                cambios, errores = [], []
                for tabla, filas, col, ids in (("knowledge", kn, "contenido_es", FACTS),
                                               ("scenarios", sc, "template_es", SCENARIOS)):
                    por_id = {r["id"]: r[col] for r in filas}
                    for i in ids:
                        actual = por_id.get(i)
                        if actual is None:
                            errores.append(f"{tabla} {i}: записи нет"); continue
                        if "45 min" in actual and "30 min" not in actual:
                            print(f"{tabla} {i}: уже 45"); continue
                        nuevo = nuevo_texto(actual)
                        if nuevo is None:
                            errores.append(f"{tabla} {i}: «30 min» не ровно одно: {actual[:90]!r}"); continue
                        cambios.append((tabla, col, i, nuevo))
                        print(f"{tabla} {i}:\n  было:   {actual}\n  станет: {nuevo}")
                for e in errores:
                    print("ОШИБКА:", e)
                if errores:
                    print("Ничего не записано."); return 1
                if not cambios:
                    print("Уже применено."); return 0
                if not args.force:
                    print("Сухой прогон: ничего не записано. Для записи: --force"); return 0
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                backup = ROOT / "docs" / "backups" / f"call_45_before_{stamp}.json"
                backup.parent.mkdir(parents=True, exist_ok=True)
                backup.write_text(json.dumps({"knowledge": [dict(r) for r in kn],
                                              "scenarios": [dict(r) for r in sc]}, ensure_ascii=False, indent=1))
                print("Бэкап:", backup)
                for tabla, col, i, nuevo in cambios:
                    extra = ", updated_by = 'patch_call_45_2026_11_26'" if tabla == "knowledge" else ""
                    st = await conn.execute(f"UPDATE {tabla} SET {col} = $2, updated_at = now(){extra} WHERE id = $1",
                                            i, nuevo)
                    if st != "UPDATE 1":
                        raise RuntimeError(f"{tabla} {i}: {st} — откатываю транзакцию")
        print(f"Записано: {len(cambios)}")
    finally:
        await db.close_pool()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
