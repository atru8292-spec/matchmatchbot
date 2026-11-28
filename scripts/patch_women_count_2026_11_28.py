"""Сколько девушек в базе: 10,000 (владелица 2026-11-28: «в базе 10к»). Раньше в фактах и сценариях было то «más de
3,000», то «alrededor de 6,000» — бот называл разные цифры.

Правятся 3 факта (knowledge.contenido_es) и сценарии №16, №19, №20 (scenarios.template_es): только фраза с числом.
Запись — только если старая фраза на месте (иначе ошибка, ничего не пишем); одна транзакция, FOR UPDATE; бэкап в
docs/backups/. --revert возвращает прежние фразы.

    venv/bin/python -m scripts.patch_women_count_2026_11_28                  # сухой прогон
    venv/bin/python -m scripts.patch_women_count_2026_11_28 --force          # запись
    venv/bin/python -m scripts.patch_women_count_2026_11_28 --revert --force # откат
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

ROOT = Path(__file__).resolve().parent.parent

# (таблица, id) → (было, станет) — фраза внутри текста
CAMBIOS = {
    ("knowledge", "service_women_3000"): ("más de 3,000 mujeres", "más de 10,000 mujeres"),
    ("knowledge", "agency_about"): ("alrededor de 6,000 mujeres", "alrededor de 10,000 mujeres"),
    ("knowledge", "agency_women_ages"): ("alrededor de 6,000 mujeres", "alrededor de 10,000 mujeres"),
    ("scenarios", 16): ("más de 3,000 mujeres", "más de 10,000 mujeres"),
    ("scenarios", 19): ("más de 3,000 solteras", "más de 10,000 solteras"),
    ("scenarios", 20): ("más de 3,000 mujeres", "más de 10,000 mujeres"),
    # «где живут» (владелица 2026-11-28: «сказать, в базе 10к, подберем под предпочтения»; «большинство в Мексике» — №20)
    ("knowledge", "agency_women_location"): (
        "Muchas ya viven en el extranjero y otras siguen en sus países.",
        "Muchas viven en México y otras siguen en sus países, abiertas a mudarse. En nuestra base hay más de "
        "10,000 mujeres y te presento a las que van con tus preferencias."),
}
# первый вариант этого факта (2026-11-28, был на проде полчаса) начинался с «La mayoría…» — по сходству слов пропускал
# неподтвержденное «La mayoría de las mujeres habla inglés…»; переход с него на новый текст
PREVIO = {("knowledge", "agency_women_location"):
          "La mayoría vive en México y otras siguen en sus países, abiertas a mudarse. En la base tenemos más de "
          "10,000 mujeres y buscamos según tus preferencias."}
COL = {"knowledge": "contenido_es", "scenarios": "template_es"}
# подсказка модели в факте о возрасте тоже называла «unas 6,000» — модель брала цифру оттуда (живая проверка 2026-11-28)
COMO = {("knowledge", "agency_women_ages"): ("en la base hay unas 6,000", "en la base hay más de 10,000")}


def plan(current: dict, revert: bool) -> tuple[dict, list[str]]:
    """Чистая функция: {(таблица, id): новый текст} и ошибки. Уже применённое — пропуск."""
    changes, errors = {}, []
    for key, (old, new) in CAMBIOS.items():
        src, dst = (new, old) if revert else (old, new)
        cur = current.get(key)
        if cur is not None and not revert and PREVIO.get(key) and cur.strip() == PREVIO[key]:
            changes[key] = new                     # с первого варианта — сразу на новый
            continue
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
                como_cur = {k: (await conn.fetchval("SELECT como_responder FROM knowledge WHERE id = $1 FOR UPDATE", k[1]))
                            or "" for k in COMO}
                como_ch = {}
                for k, (old, new) in COMO.items():
                    src, dst = (new, old) if args.revert else (old, new)
                    if src in como_cur[k]:
                        como_ch[k] = como_cur[k].replace(src, dst)
                    elif dst not in como_cur[k]:
                        errors.append(f"{k} como_responder: нет фразы {src!r}")
                for e in errors:
                    print("ОШИБКА:", e)
                if errors:
                    print("Ничего не записано.")
                    return 1
                if not changes and not como_ch:
                    print("Уже применено — менять нечего.")
                    return 0
                for k in como_ch:
                    print(f"{k} como_responder: {COMO[k][0]!r} → {COMO[k][1]!r}")
                for k, new in changes.items():
                    old, nw = CAMBIOS[k] if not args.revert else CAMBIOS[k][::-1]
                    print(f"{k}: {old!r} → {nw!r}")
                if not args.force:
                    print("Сухой прогон: ничего не записано. Для записи: --force")
                    return 0
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                backup = ROOT / "docs" / "backups" / f"women_count_before_{stamp}.json"
                backup.parent.mkdir(parents=True, exist_ok=True)
                backup.write_text(json.dumps([{"table": k[0], "id": k[1], "text": v} for k, v in current.items()]
                                             + [{"table": "knowledge.como_responder", "id": k[1], "text": v}
                                                for k, v in como_cur.items()], ensure_ascii=False, indent=1))
                print("Бэкап:", backup)
                for (tabla, rid), new in changes.items():
                    await conn.execute(f"UPDATE {tabla} SET {COL[tabla]} = $2, updated_at = now() WHERE id = $1", rid, new)
                for (_, rid), new in como_ch.items():
                    await conn.execute("UPDATE knowledge SET como_responder = $2, updated_at = now() WHERE id = $1", rid, new)
                print("Записано.")
                return 0
    finally:
        await db.close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
