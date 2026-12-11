"""Новое приветствие Ани одним сообщением (Аня 2026-12-10, Арина 2026-12-11): от Анны, ссылка на её Instagram,
база Риты «México y Estados Unidos», 200 пар, подбор и ивенты, вопрос «ивент или подбор» в конце (под ним кнопки).

Строки — через один перенос: пустая строка делит текст на отдельные сообщения (ai_conversation._bubbles_of). Два
смайлика пропускает sender.un_emoji (SALUDO_HEAD). Запись только если в базе приветствие Риты; одна транзакция,
FOR UPDATE; бэкап в docs/backups/. --revert возвращает приветствие Риты.

    venv/bin/python -m scripts.patch_greeting_anna_2026_12_11                  # сухой прогон
    venv/bin/python -m scripts.patch_greeting_anna_2026_12_11 --force          # запись
    venv/bin/python -m scripts.patch_greeting_anna_2026_12_11 --revert --force # откат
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
OLD = ("Hola! Somos Match Match Agency, una agencia internacional de matchmaking.\n\n"
       "En tres años hemos creado la mayor base de datos de mujeres eslavas solteras en México y Estados Unidos, y "
       "hemos formado más de 200 parejas felices.\n\n"
       "¿Te interesa asistir a uno de nuestros *eventos de solteros* o conocer nuestro servicio de *matchmaking "
       "personalizado*?")
NEW = ("Hola! Soy Anna, fundadora de Match Match Agency 🤍 Me gustaría ayudarte a encontrar una relación seria. "
       "Aquí puedes conocerme: instagram.com/rusaencdmx\n"
       "En tres años hemos creado la mayor base de datos de mujeres eslavas solteras en México y Estados Unidos, y "
       "ya hemos formado más de 200 parejas 💍\n"
       "Puedo presentarte personalmente a mujeres que selecciono según lo que buscas, y también organizamos eventos "
       "exclusivos en Ciudad de México para conocerlas en persona.\n"
       "No se trata de conocer a muchas mujeres, sino a la indicada. ¿Qué te interesa más: nuestros *eventos de "
       "solteros* o el *matchmaking personalizado*?")


def plan(current: str | None, revert: bool) -> tuple[str | None, str | None]:
    """Чистая функция: (новый текст или None, ошибка или None). Уже применённое — (None, None)."""
    src, dst = (NEW, OLD) if revert else (OLD, NEW)
    if current is None:
        return None, f"{KB_ID}: записи нет"
    cur = current.strip()
    if cur == dst:
        return None, None
    if cur == src:
        return dst, None
    return None, f"{KB_ID}: текст в базе не тот, что ожидали — не трогаю:\n{current}"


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
                backup = ROOT / "docs" / "backups" / f"greeting_anna_before_{stamp}.json"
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
