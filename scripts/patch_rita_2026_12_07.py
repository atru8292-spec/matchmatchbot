"""Новое приветствие и «más de 200 parejas» (Рита 2026-12-07, Арина «да»).

Приветствие greeting_hola — текст Риты («Hola! Somos Match Match Agency… más de 200 parejas felices… ¿Te interesa…
eventos de solteros o… matchmaking personalizado?»). Число пар 180 → 200 во всех фактах и сценариях №6 и №19, чтобы бот
не противоречил приветствию. Запись — только если старая фраза на месте; одна транзакция, FOR UPDATE; бэкап в
docs/backups/. --revert возвращает прежние тексты.

    venv/bin/python -m scripts.patch_rita_2026_12_07                  # сухой прогон
    venv/bin/python -m scripts.patch_rita_2026_12_07 --force          # запись
    venv/bin/python -m scripts.patch_rita_2026_12_07 --revert --force # откат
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

GREETING_OLD = '¡Hola! 🤍\n\nSoy Anna, fundadora de Match Match Agency. Cuéntame qué estás buscando y yo te digo qué creo que te conviene más. 😉 Puedo presentarte personalmente mujeres que seleccione para ti, tomando en cuenta tu personalidad, tu estilo de vida y lo que realmente quieres encontrar. O, si prefieres algo más espontáneo, tenemos nuestro próximo evento en CDMX, donde vas a poder conocer en persona a varias mujeres solteras que también están buscando una relación seria.\n\nLa idea no es que conozcas a muchas mujeres, sino que conozcas a las correctas. ❤️'
GREETING_NEW = 'Hola! Somos Match Match Agency, una agencia internacional de matchmaking.\n\nEn tres años hemos creado la mayor base de datos de mujeres eslavas solteras en México y hemos formado más de 200 parejas felices.\n\n¿Te interesa asistir a uno de nuestros *eventos de solteros* o conocer nuestro servicio de *matchmaking personalizado*?'

# (таблица, id) → (было, станет) — фраза внутри текста (приветствие — целиком)
CAMBIOS = {
    ("knowledge", "greeting_hola"): (GREETING_OLD, GREETING_NEW),
    ("knowledge", "agency_trust"): ("más de 180 parejas", "más de 200 parejas"),
    ("knowledge", "obj_event_price"): ("más de 180 parejas formadas", "más de 200 parejas formadas"),
    ("knowledge", "agency_about"): ("alrededor de 180 parejas", "más de 200 parejas"),
    ("knowledge", "service_couples"): ("más de 180 parejas", "más de 200 parejas"),
    ("knowledge", "event_owner_facts_2026_10_23"): ("más de 180 parejas formadas", "más de 200 parejas formadas"),
    ("scenarios", 6): ("más de 180 parejas", "más de 200 parejas"),
    ("scenarios", 19): ("más de 180 parejas", "más de 200 parejas"),
}
PREVIO: dict = {}
COL = {"knowledge": "contenido_es", "scenarios": "template_es"}
COMO = {("knowledge", "agency_about"): ("responde con las 180 parejas", "responde con las más de 200 parejas")}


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
                backup = ROOT / "docs" / "backups" / f"rita_intro_before_{stamp}.json"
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
