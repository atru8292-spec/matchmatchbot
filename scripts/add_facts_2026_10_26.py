"""Факты владелицы 2026-10-26 в базу знаний прод-БД.

Запуск только при деплое, после отдельного «ок» владелицы:
    venv/bin/python -m scripts.add_facts_2026_10_26            # сухой прогон: что вставится и выключится, без записи
    venv/bin/python -m scripts.add_facts_2026_10_26 --write    # запись с эмбеддингами

Пишет из knowledge/seed.json (тот же путь, что scripts/import_knowledge.py --ids …):
- новые: event_frequency (ивенты раз в месяц), event_women_location (девушки ивента живут в CDMX или рядом),
  event_call_duration (звонок перед ивентом около 15 минут), event_women_ages (девушкам на ивенте от 29 до 50,
  2026-10-27), agency_women_ages (подбор под возраст, база около 6000, ищем и за её пределами, 2026-10-27),
  agency_women_origin (русские, белоруски, украинки), agency_women_location (многие за границей, есть и в своих
  странах), agency_clients_main (клиенты из Мексики, США и Европы);
- обновляет (решение владелицы 2026-10-27): event_halloween (тема «Esta vez es una noche de máscaras 🎭»),
  event_costume_optional (дресс-код: смокинг или костюм, маску даём мы, все в масках), event_price (цена
  «~9000 MXN~ $6,000 MXN» через [event_precio], без «потом подорожает»);
- выключает (в seed activo=false): service_women_location (заменена agency_women_location) и
  agency_clients_countries (заменена agency_clients_main).
Перед записью бэкап таблицы knowledge в docs/backups/. Остальные записи не трогаются. Если запись в БД правили
вручную (мини-CRM), её activo, confirmado и contenido_es не перезаписываются: сухой прогон это покажет.
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from scripts import import_knowledge  # noqa: E402

NUEVOS = ("event_frequency", "event_women_location", "event_call_duration", "event_women_ages", "agency_women_origin",
          "agency_women_location", "agency_women_ages", "agency_clients_main",
          "event_halloween", "event_costume_optional", "event_price")         # тема, дресс-код, цена (2026-10-27)
APAGAR = ("service_women_location", "agency_clients_countries", "event_price_steps")   # этапы цены — никогда (2026-10-27)
FACT_IDS = NUEVOS + APAGAR


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a not in ("--write",) for a in args):
        print("Флаги: без флагов — сухой прогон, --write — записать.")
        return 2
    sys.argv = ["import_knowledge", "--ids", ",".join(FACT_IDS)] + args
    return asyncio.run(import_knowledge.main())


if __name__ == "__main__":
    sys.exit(main())
