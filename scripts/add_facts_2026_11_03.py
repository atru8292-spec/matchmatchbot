"""Язык девушек, решения владелицы 2026-11-03, в базу знаний прод-БД.

    venv/bin/python -m scripts.add_facts_2026_11_03            # сухой прогон: что вставится и выключится, без записи
    venv/bin/python -m scripts.add_facts_2026_11_03 --write    # запись (бэкап таблицы knowledge перед каждой частью)

- новые, с эмбеддингами (только они): event_women_language (ивент: «La mayoría de las chicas que van al evento habla
  otros idiomas además del ruso, como inglés o español.»), agency_women_language (агентство: «Podemos encontrarte a una
  chica que te quede bien en todo, también en el idioma.»);
- выключает без пересчёта векторов (в seed activo=false): event_women_languages и agency_languages — противоречили
  друг другу и решениям владелицы.
Пишет из knowledge/seed.json через scripts/import_knowledge.py --ids …
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from scripts import import_knowledge  # noqa: E402

NUEVOS = ("event_women_language", "agency_women_language")
APAGAR = ("event_women_languages", "agency_languages")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a not in ("--write",) for a in args):
        print("Флаги: без флагов — сухой прогон, --write — записать.")
        return 2
    rc = 0
    for ids, extra in ((NUEVOS, []), (APAGAR, ["--no-embeddings"])):
        sys.argv = ["import_knowledge", "--ids", ",".join(ids)] + args + (extra if args else [])
        rc = rc or asyncio.run(import_knowledge.main()) or 0
    return rc


if __name__ == "__main__":
    sys.exit(main())
