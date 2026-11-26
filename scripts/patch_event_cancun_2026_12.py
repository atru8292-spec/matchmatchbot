"""Факты базы знаний под ивент 9 декабря в Канкуне (решения владелицы 2026-11-26).

Ивент в Канкуне анонсируем всем, не только тем, кто там живёт. Если лид не в Канкуне или не
может поехать — следующий ивент в январе в CDMX. Про девушек город не называем.

Меняется только contenido_es четырёх фактов (поиск идёт по cuando_usar — эмбеддинги не
пересчитываются). Замена только если текущий текст ровно тот, что ожидаем (иначе ничего не
пишем). Перед записью — бэкап строк в docs/backups/. Кэш знаний живёт 60 с — рестарт не нужен.

10 декабря (после ивента) — откат к текстам про CDMX: --revert.

venv/bin/python -m scripts.patch_event_cancun_2026_12               # сухой прогон
venv/bin/python -m scripts.patch_event_cancun_2026_12 --force       # запись
venv/bin/python -m scripts.patch_event_cancun_2026_12 --revert      # сухой прогон отката
venv/bin/python -m scripts.patch_event_cancun_2026_12 --revert --force
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

import db

ROOT = Path(__file__).resolve().parent.parent
UPDATED_BY = "patch_event_cancun_2026_12"

# id: (текст про CDMX — как в проде 2026-11-26, текст под Канкун)
FACTS = {
    "event_city": (
        "Por ahora los eventos son en Ciudad de México.",
        "El próximo evento es en Cancún. Si el cliente no está en Cancún o no puede ir, "
        "el siguiente evento es en enero en CDMX.",
    ),
    "event_frequency": (
        "Hacemos eventos aproximadamente una vez al mes en CDMX.",
        "Hacemos eventos aproximadamente una vez al mes. El próximo es en Cancún y en enero "
        "volvemos a CDMX.",
    ),
    "event_women_location": (
        "Las mujeres que vienen al evento viven en la Ciudad de México o cerca.",
        "Las mujeres que vienen al evento son eslavas, solteras y viven en México.",
    ),
    "event_women_profile": (
        "Las mujeres son eslavas, educadas, viven en CDMX y buscan una relación seria.",
        "Las mujeres son eslavas, educadas y buscan una relación seria.",
    ),
}


def plan(current: dict[str, str], revert: bool) -> tuple[dict[str, str], list[str]]:
    """Чистая функция: {id: новый текст} и ошибки. Уже применённое — пропуск, не ошибка."""
    changes, errors = {}, []
    for fid, (cdmx, cancun) in FACTS.items():
        old, new = (cancun, cdmx) if revert else (cdmx, cancun)
        text = current.get(fid)
        if text is None:
            errors.append(f"{fid}: записи нет")
        elif text.strip() == new:
            continue
        elif text.strip() != old:
            errors.append(f"{fid}: текст не тот, что ожидали: {text[:80]!r}")
        else:
            changes[fid] = new
    return changes, errors


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="записать (без флага — сухой прогон)")
    ap.add_argument("--revert", action="store_true", help="вернуть тексты про CDMX")
    args = ap.parse_args()

    await db.init_pool()
    pool = db._get_pool()
    rows = await pool.fetch("SELECT id, contenido_es FROM knowledge WHERE id = ANY($1::text[])",
                            list(FACTS))
    current = {r["id"]: r["contenido_es"] or "" for r in rows}
    changes, errors = plan(current, args.revert)
    for e in errors:
        print("ОШИБКА:", e)
    if errors:
        print("Ничего не записано.")
        return 1
    if not changes:
        print("Уже применено — менять нечего.")
        return 0
    for fid, new in changes.items():
        print(f"{fid}:\n  было:   {current[fid]}\n  станет: {new}")
    if not args.force:
        print("Сухой прогон: ничего не записано. Для записи: --force")
        return 0

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = ROOT / "docs" / "backups" / f"knowledge_event_cancun_before_{stamp}.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    full = await pool.fetch("SELECT id, contenido_es, updated_by, updated_at FROM knowledge "
                            "WHERE id = ANY($1::text[])", list(changes))
    backup.write_text(json.dumps([{k: str(v) if v is not None else None for k, v in dict(r).items()}
                                  for r in full], ensure_ascii=False, indent=1))
    print("Бэкап:", backup)
    async with pool.acquire() as conn:
        async with conn.transaction():
            for fid, new in changes.items():
                await conn.execute("UPDATE knowledge SET contenido_es = $2, updated_by = $3, "
                                   "updated_at = now() WHERE id = $1", fid, new, UPDATED_BY)
    print(f"Записано: {len(changes)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
