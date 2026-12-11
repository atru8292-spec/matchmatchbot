"""«30 mujeres» → «hasta 40 mujeres» (Арина 2026-12-11: «до 40»; приветствие Риты v3 уже говорит «hasta 40»). Мужчин
оставляем 30 — так на странице ивента. Факты базы event_attendees, event_owner_facts_2026_10_23, obj_event_price и
сценарий №51 (цена и детали). Фраза внутри текста; запись только если старая фраза на месте; одна транзакция,
FOR UPDATE; бэкап в docs/backups/; --revert возвращает «30».

    venv/bin/python -m scripts.patch_hasta_40_2026_12_11                  # сухой прогон
    venv/bin/python -m scripts.patch_hasta_40_2026_12_11 --force          # запись
    venv/bin/python -m scripts.patch_hasta_40_2026_12_11 --revert --force # откат
"""
import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

import db  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
COL = {"knowledge": "contenido_es", "scenarios": "template_es"}
# (таблица, id) → (было, станет)
CAMBIOS = {
    ("knowledge", "event_attendees"): ("Van 30 mujeres eslavas solteras y 30 hombres solteros.",
                                       "Van hasta 40 mujeres eslavas solteras y 30 hombres solteros."),
    ("knowledge", "event_owner_facts_2026_10_23"): ("puedes platicar con cada una de las 30 mujeres.",
                                                    "van hasta 40 mujeres y puedes platicar con cada una."),
    ("knowledge", "obj_event_price"): ("conocer en persona a 30 mujeres solteras", "conocer en persona hasta 40 mujeres solteras"),
    ("scenarios", 51): ("Habrá 30 mujeres y 30 hombres solteros", "Habrá hasta 40 mujeres y 30 hombres solteros"),
}


def plan(current: dict, revert: bool) -> tuple[dict, list[str]]:
    """Чистая функция: ({(таблица, id): новый текст}, ошибки). Уже применённое — пропуск."""
    changes, errors = {}, []
    for key, (old, new) in CAMBIOS.items():
        src, dst = (new, old) if revert else (old, new)
        cur = current.get(key)
        if cur is None:
            errors.append(f"{key}: записи нет")
        elif dst in cur and src not in cur:
            continue
        elif src not in cur:
            errors.append(f"{key}: нет фразы {src!r}")
        else:
            changes[key] = cur.replace(src, dst)
    return changes, errors


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--revert", action="store_true")
    args = ap.parse_args()
    await db.init_pool()
    try:
        async with db._get_pool().acquire() as conn:
            async with conn.transaction():
                current: dict = {}
                for tabla, col in COL.items():
                    ids = [k[1] for k in CAMBIOS if k[0] == tabla]
                    cast = "text[]" if tabla == "knowledge" else "int[]"
                    for r in await conn.fetch(f"SELECT id, {col} AS t FROM {tabla} WHERE id = ANY($1::{cast}) FOR UPDATE",
                                              ids):
                        current[(tabla, r["id"])] = r["t"] or ""
                changes, errors = plan(current, args.revert)
                for e in errors:
                    print("ОШИБКА:", e)
                if errors:
                    print("Ничего не записано.")
                    return 1
                if not changes:
                    print("Уже применено — менять нечего.")
                    return 0
                for k in changes:
                    old, new = CAMBIOS[k] if not args.revert else CAMBIOS[k][::-1]
                    print(f"{k}: {old!r} → {new!r}")
                if not args.force:
                    print("Сухой прогон: ничего не записано. Для записи: --force")
                    return 0
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                backup = ROOT / "docs" / "backups" / f"hasta_40_before_{stamp}.json"
                backup.parent.mkdir(parents=True, exist_ok=True)
                backup.write_text(json.dumps([{"table": k[0], "id": k[1], "text": v} for k, v in current.items()],
                                             ensure_ascii=False, indent=1))
                print("Бэкап:", backup)
                for (tabla, rid), new in changes.items():
                    await conn.execute(f"UPDATE {tabla} SET {COL[tabla]} = $2, updated_at = now() WHERE id = $1", rid, new)
                print("Записано.")
                return 0
    finally:
        await db.close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
