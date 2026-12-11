"""Приветствие v3 (2026-12-11): Аня — убрать 💍; Рита — свой абзац про подбор (1:1 или ивенты, до 40 женщин за вечер).

Одно сообщение (строки через один перенос), в конце вопрос «ивент или подбор» (кнопки). Запись только если в базе v2
(patch_greeting_anna_v2_2026_12_11.NEW); бэкап в docs/backups/; --revert возвращает v2.

    venv/bin/python -m scripts.patch_greeting_anna_v3_2026_12_11                  # сухой прогон
    venv/bin/python -m scripts.patch_greeting_anna_v3_2026_12_11 --force          # запись
    venv/bin/python -m scripts.patch_greeting_anna_v3_2026_12_11 --revert --force # откат
"""
import asyncio
import sys

sys.path.insert(0, ".")

from scripts import patch_greeting_anna_2026_12_11 as base  # noqa: E402
from scripts import patch_greeting_anna_v2_2026_12_11 as v2  # noqa: E402

OLD = v2.NEW
NEW = ("Hola! Soy Anna, fundadora de Match Match Agency 🤍 Me gustaría ayudarte a encontrar una relación seria.\n"
       "Mi Instagram: instagram.com/rusaencdmx\n"
       "Nuestra agencia: matchmatchagency.com/es\n"
       "En tres años hemos creado la mayor base de datos de mujeres eslavas solteras en México y Estados Unidos, y "
       "ya hemos formado más de 200 parejas.\n"
       "Primero te conocemos y entendemos qué buscas para presentarte de manera personalizada a mujeres compatibles "
       "contigo. Puedes conocerlas a través de encuentros individuales (1:1) o durante nuestros eventos exclusivos en "
       "Ciudad de México, donde tendrás la oportunidad de conocer hasta 40 mujeres eslavas solteras en una sola noche.\n"
       "No se trata de conocer a muchas mujeres, sino a la indicada. ¿Qué te interesa más: nuestros *eventos de "
       "solteros* o el *matchmaking personalizado*?")


def plan(current: str | None, revert: bool) -> tuple[str | None, str | None]:
    src, dst = (NEW, OLD) if revert else (OLD, NEW)
    if current is None:
        return None, f"{base.KB_ID}: записи нет"
    cur = current.strip()
    if cur == dst:
        return None, None
    if cur == src:
        return dst, None
    return None, f"{base.KB_ID}: текст в базе не тот, что ожидали — не трогаю:\n{current}"


if __name__ == "__main__":
    base.OLD, base.NEW, base.plan = OLD, NEW, plan        # та же запись, бэкап и откат, другие тексты
    sys.exit(asyncio.run(base.main()))
