"""Факт «на ивенте платить нельзя» в базу знаний прод-БД (решение владелицы 2026-10-26).

Запуск только после отдельного «ок» владелицы:
    venv/bin/python -m scripts.add_fact_pago_evento            # сухой прогон: что вставится, без записи
    venv/bin/python -m scripts.add_fact_pago_evento --write    # запись одной записи с эмбеддингом

Тот же путь, что scripts/import_knowledge.py --ids event_pay_onsite: запись берётся из
knowledge/seed.json, перед записью бэкап таблицы knowledge в docs/backups/, остальные записи
не трогаются, ручные правки в БД не перезаписываются.
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from scripts import import_knowledge  # noqa: E402

FACT_ID = "event_pay_onsite"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a not in ("--write",) for a in args):
        print("Флаги: без флагов — сухой прогон, --write — записать.")
        return 2
    sys.argv = ["import_knowledge", "--ids", FACT_ID] + args
    return asyncio.run(import_knowledge.main())


if __name__ == "__main__":
    sys.exit(main())
