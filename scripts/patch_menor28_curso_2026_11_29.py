"""Сценарий №7: последняя фраза без слов «cursos en línea» (владелица 2026-11-29: «может не писать прям онлайн
курсы», выбран вариант 2). Ссылка на курсы остается. Идет поверх patch_menor28_2026_11_29.

Запись — только если текущий текст ровно тот, что ожидаем (иначе ничего не пишем); проверка и запись в одной
транзакции (SELECT … FOR UPDATE); бэкап в docs/backups/. --revert возвращает прежний текст.

    venv/bin/python -m scripts.patch_menor28_curso_2026_11_29                  # сухой прогон
    venv/bin/python -m scripts.patch_menor28_curso_2026_11_29 --force          # запись
    venv/bin/python -m scripts.patch_menor28_curso_2026_11_29 --revert --force # откат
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

_INICIO = ("Gracias por escribirme 🤍 Por ahora nuestras clientas suelen buscar dentro de otro rango de edad, así que "
           "ahorita se me complica encontrarte el match ideal.\n\nTe anoto en nuestra lista de espera y, si más "
           "adelante surge algo que vaya contigo, con gusto te escribo ✨\n\n")

# id → (было, станет). «Было» — текст после patch_menor28_2026_11_29 (в проде с 2026-11-29 03:04 UTC).
TEXTS = {
    7: (_INICIO + "Y si te interesa, tenemos cursos en línea sobre cómo conocer y conectar con mujeres eslavas, "
                  "aquí: [course_link]",
        _INICIO + "Y si te interesa, aquí hay más sobre cómo conocer y conectar con mujeres eslavas: [course_link]"),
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
                backup = ROOT / "docs" / "backups" / f"menor28_curso_before_{stamp}.json"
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
