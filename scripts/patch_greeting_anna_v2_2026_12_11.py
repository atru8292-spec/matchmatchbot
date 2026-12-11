"""Приветствие, правки Ани и Риты (2026-12-11): две ссылки — её Instagram и сайт агентства; вместо «Puedo presentarte
personalmente» (звучит как «просто Аня», Рита) — голос агентства и процесс: «te conocemos… te presentamos de forma
intencional» (её «intencional»: знакомим под твои намерения, всё серьезно).

Одно сообщение (строки через один перенос), два смайлика (sender.SALUDO_HEAD), в конце вопрос «ивент или подбор» —
под ним кнопки. Запись только если в базе прошлая версия (patch_greeting_anna_2026_12_11.NEW); бэкап в docs/backups/;
--revert возвращает прошлую версию.

    venv/bin/python -m scripts.patch_greeting_anna_v2_2026_12_11                  # сухой прогон
    venv/bin/python -m scripts.patch_greeting_anna_v2_2026_12_11 --force          # запись
    venv/bin/python -m scripts.patch_greeting_anna_v2_2026_12_11 --revert --force # откат
"""
import asyncio
import sys

sys.path.insert(0, ".")

from scripts import patch_greeting_anna_2026_12_11 as base  # noqa: E402

OLD = base.NEW
NEW = ("Hola! Soy Anna, fundadora de Match Match Agency 🤍 Me gustaría ayudarte a encontrar una relación seria.\n"
       "Mi Instagram: instagram.com/rusaencdmx\n"
       "Nuestra agencia: matchmatchagency.com/es\n"
       "En tres años hemos creado la mayor base de datos de mujeres eslavas solteras en México y Estados Unidos, y "
       "ya hemos formado más de 200 parejas 💍\n"
       "Primero te conocemos y entendemos qué buscas, y luego te presentamos de forma intencional a mujeres "
       "compatibles contigo. También organizamos eventos exclusivos en Ciudad de México para conocerlas en persona.\n"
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
