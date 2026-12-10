"""Приветствие Риты: «en México» → «en México y Estados Unidos» (Арина 2026-12-10).

Меняется одна фраза в knowledge.greeting_hola. Запись только если старая фраза на месте; одна транзакция,
FOR UPDATE; бэкап в docs/backups/. --revert возвращает прежний текст.

    venv/bin/python -m scripts.patch_greeting_usa_2026_12_10                  # сухой прогон
    venv/bin/python -m scripts.patch_greeting_usa_2026_12_10 --force          # запись
    venv/bin/python -m scripts.patch_greeting_usa_2026_12_10 --revert --force # откат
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
KB_ID = "greeting_hola"
OLD = "mujeres eslavas solteras en México y hemos formado"
NEW = "mujeres eslavas solteras en México y Estados Unidos, y hemos formado"


def plan(current: str | None, revert: bool) -> tuple[str | None, str | None]:
    """Чистая функция: (новый текст или None, ошибка или None). Уже применённое — (None, None)."""
    src, dst = (NEW, OLD) if revert else (OLD, NEW)
    if current is None:
        return None, f"{KB_ID}: записи нет"
    if src in current:
        return current.replace(src, dst), None
    if dst in current:
        return None, None
    return None, f"{KB_ID}: нет фразы {src!r}"


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--revert", action="store_true")
    args = ap.parse_args()
    await db.init_pool()
    try:
        async with db._get_pool().acquire() as conn:
            async with conn.transaction():
                current = await conn.fetchval("SELECT contenido_es FROM knowledge WHERE id = $1 FOR UPDATE", KB_ID)
                new, error = plan(current, args.revert)
                if error:
                    print("ОШИБКА:", error, "\nНичего не записано.")
                    return 1
                if new is None:
                    print("Уже применено — менять нечего.")
                    return 0
                print("Станет:\n" + new)
                if not args.force:
                    print("\nСухой прогон: ничего не записано. Для записи: --force")
                    return 0
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                backup = ROOT / "docs" / "backups" / f"greeting_usa_before_{stamp}.json"
                backup.parent.mkdir(parents=True, exist_ok=True)
                backup.write_text(json.dumps({"table": "knowledge", "id": KB_ID, "text": current},
                                             ensure_ascii=False, indent=1))
                print("Бэкап:", backup)
                await conn.execute("UPDATE knowledge SET contenido_es = $2, updated_at = now() WHERE id = $1", KB_ID, new)
                print("Записано.")
                return 0
    finally:
        await db.close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
