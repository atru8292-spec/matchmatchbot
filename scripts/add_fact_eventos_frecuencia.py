"""Факт «ивенты примерно раз в месяц» в базу знаний прод-БД (подтверждено владелицей 2026-10-26).

Запуск только при деплое, после отдельного «ок» владелицы:
    venv/bin/python -m scripts.add_fact_eventos_frecuencia            # сухой прогон: что вставится, без записи
    venv/bin/python -m scripts.add_fact_eventos_frecuencia --write    # запись одной записи с эмбеддингом

Тот же путь, что scripts/import_knowledge.py --ids event_frequency: запись берётся из
knowledge/seed.json, перед записью бэкап таблицы knowledge в docs/backups/, остальные записи
не трогаются, ручные правки в БД не перезаписываются.
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from scripts import import_knowledge  # noqa: E402

FACT_ID = "event_frequency"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a not in ("--write",) for a in args):
        print("Флаги: без флагов — сухой прогон, --write — записать.")
        return 2
    sys.argv = ["import_knowledge", "--ids", FACT_ID] + args
    return asyncio.run(import_knowledge.main())


if __name__ == "__main__":
    sys.exit(main())
