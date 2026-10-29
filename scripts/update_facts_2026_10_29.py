"""Факты агентства без канцелярита (задача владелицы 2026-10-29) в базу знаний прод-БД.

Запуск только при деплое, после «ок» владелицы:
    venv/bin/python -m scripts.update_facts_2026_10_29            # сухой прогон: что обновится, без записи
    venv/bin/python -m scripts.update_facts_2026_10_29 --write    # запись (эмбеддинги — только этих записей)

Пишет из knowledge/seed.json (тот же путь, что scripts/import_knowledge.py --ids …), смысл фактов тот же:
- agency_women_ages: подбор под возраст, который он ищет, в базе около 6000, при необходимости ищем и вне базы
  (было «si hace falta, buscamos también fuera de la base»);
- agency_women_origin: без повтора вопроса в начале («Las mujeres de la agencia son…»);
- agency_women_location: без хвоста «Te platico más en la llamada.» (когда сказать про звонок — в como_responder);
- agency_about: без «Con gusto te ayudamos…»;
- agency_call_duration: без перевода с сайта («Participa en una llamada gratuita…»), 30 минут остаются.
Перед записью бэкап таблицы knowledge в docs/backups/. Остальные записи не трогаются.
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from scripts import import_knowledge  # noqa: E402

FACT_IDS = ("agency_women_ages", "agency_women_origin", "agency_women_location", "agency_about", "agency_call_duration")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a not in ("--write",) for a in args):
        print("Флаги: без флагов — сухой прогон, --write — записать.")
        return 2
    sys.argv = ["import_knowledge", "--ids", ",".join(FACT_IDS)] + args
    return asyncio.run(import_knowledge.main())


if __name__ == "__main__":
    sys.exit(main())
