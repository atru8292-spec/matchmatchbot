"""Напоминания об ивенте без хвоста «Cualquier duda me avisas / me escribes» (владелица 2026-11-28: «хорошо их
прописать»; по её правилам бот не пишет «si tienes alguna duda» и «me avisas»). Правятся №50 («mañana es el evento»)
и №47 («hoy es el gran día», оплатившим). Остальной текст — дословно её.

Запись — только если текущий текст ровно тот, что ожидаем (иначе ничего не пишем); проверка и запись в одной
транзакции (SELECT … FOR UPDATE); бэкап в docs/backups/. --revert возвращает прежние тексты.

    venv/bin/python -m scripts.patch_reminders_2026_11_28                  # сухой прогон
    venv/bin/python -m scripts.patch_reminders_2026_11_28 --force          # запись
    venv/bin/python -m scripts.patch_reminders_2026_11_28 --revert --force # откат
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
    50: ("Hola! 🤍 te recuerdo que mañana es el evento ✨ Te espero a las [event_time] en [event_address]. "
         "Cualquier duda me avisas 🤍",
         "Hola! 🤍 te recuerdo que mañana es el evento. Te espero a las [event_time] en [event_address]."),
    47: ("Hola! Hoy es el gran día, te espero a las [event_time] ✨\n\nLa ubicación es [event_address]. Llega con "
         "calma, va a haber bienvenida y muchas mujeres eslavas solteras con ganas de conocer a alguien como tú.\n\n"
         "Cualquier duda me escribes, y con toda confianza te acercas a quien te llame la atención 🤍",
         "Hola! Hoy es el gran día, te espero a las [event_time] ✨\n\nLa ubicación es [event_address]. Llega con "
         "calma, va a haber bienvenida y muchas mujeres eslavas solteras con ganas de conocer a alguien como tú.\n\n"
         "Con toda confianza te acercas a quien te llame la atención 🤍"),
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
    ap.add_argument("--revert", action="store_true", help="вернуть прежние тексты")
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
                backup = ROOT / "docs" / "backups" / f"reminders_before_{stamp}.json"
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
