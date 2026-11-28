"""Фоллоу ап №59 (узнал цену и замолчал) — более продающий, её словами (владелица 2026-11-28: «чуть более продающе,
у нас примеры Ани есть?» → «да»). Новый текст — её же догон агентства (servicio.DOGON_NO) с часами звонка. Тем, кто
смотрел ивент, бот шлет свой текст (funnel.FU_PRECIO_EVENTO), №59 им не уходит.

Запись — только если текущий текст ровно тот, что ожидаем; проверка и запись в одной транзакции (SELECT … FOR UPDATE);
бэкап в docs/backups/. --revert возвращает прежний текст.

    venv/bin/python -m scripts.patch_followup59_2026_11_28                  # сухой прогон
    venv/bin/python -m scripts.patch_followup59_2026_11_28 --force          # запись
    venv/bin/python -m scripts.patch_followup59_2026_11_28 --revert --force # откат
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

# id → (было, станет). «Было» — как в проде 2026-11-28 (сверено).
TEXTS = {
    59: ("Hola [имя]! 🤍 no sé si alcanzaste a ver mi mensaje.\n\nSigo aquí si tienes dudas sobre el servicio o el "
         "evento, con gusto te cuento con calma 😊\n\nY si ya lo tienes claro, ¿te gustaría que agendemos una "
         "videollamada? Atiendo de [horario_llamada].",
         "Hola [имя]! 🤍 me gustaría enseñarte unos perfiles de nuevas mujeres que llegaron a nuestra agencia!\n\n"
         "estas disponible para una video llamada? Atiendo de [horario_llamada]"),
}


def plan(current: dict[int, str], revert: bool) -> tuple[dict[int, str], list[str]]:
    """Чистая функция: {id: новый текст} и ошибки. Уже применённое — пропуск."""
    changes, errors = {}, []
    for sid, (old, new) in TEXTS.items():
        src, dst = (new, old) if revert else (old, new)
        cur = (current.get(sid) or "").strip()
        if sid not in current:
            errors.append(f"№{sid}: записи нет")
        elif cur == dst:
            continue
        elif cur != src:
            errors.append(f"№{sid}: текст не тот, что ожидали: {cur[:90]!r}")
        else:
            changes[sid] = dst
    return changes, errors


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="записать (без флага — сухой прогон)")
    ap.add_argument("--revert", action="store_true", help="вернуть прежний текст")
    args = ap.parse_args()
    await db.init_pool()
    try:
        async with db._get_pool().acquire() as conn:
            async with conn.transaction():
                rows = await conn.fetch("SELECT id, template_es FROM scenarios WHERE id = ANY($1::int[]) FOR UPDATE",
                                        list(TEXTS))
                current = {r["id"]: r["template_es"] for r in rows}
                changes, errors = plan(current, args.revert)
                for e in errors:
                    print("ОШИБКА:", e)
                if errors:
                    print("Ничего не записано.")
                    return 1
                if not changes:
                    print("Уже применено — менять нечего.")
                    return 0
                for sid, new in changes.items():
                    print(f"№{sid}:\n  было:   {current[sid]!r}\n  станет: {new!r}")
                if not args.force:
                    print("Сухой прогон: ничего не записано. Для записи: --force")
                    return 0
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                backup = ROOT / "docs" / "backups" / f"followup59_before_{stamp}.json"
                backup.parent.mkdir(parents=True, exist_ok=True)
                backup.write_text(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=1))
                print("Бэкап:", backup)
                for sid, new in changes.items():
                    await conn.execute("UPDATE scenarios SET template_es = $2, updated_at = now() WHERE id = $1",
                                       sid, new)
                print("Записано.")
                return 0
    finally:
        await db.close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
