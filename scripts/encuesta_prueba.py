"""Опрос после ивента вручную на тестовый номер разработки …8880 — посмотреть, как выглядит (решение владелицы 2026-11-03).

На сервере:
    venv/bin/python -m scripts.encuesta_prueba            # сухой прогон: текст опроса, ничего не шлёт
    venv/bin/python -m scripts.encuesta_prueba --send     # отправить одно сообщение на …8880

Другим номерам скрипт не шлёт. Ответ с …8880 в течение 7 дней запишется как отзыв (заметка к лиду, алерт — только в чат
разработки, как все алерты по этому номеру). Ключ post_event_survey_enabled не нужен и не меняется.
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

import db  # noqa: E402
import encuesta  # noqa: E402
import sender  # noqa: E402

TELEFONO = "wa_79635708880"


async def main(argv: list[str]) -> int:
    if any(a != "--send" for a in argv):
        print("Флаги: без флагов — сухой прогон, --send — отправить на …8880.")
        return 2
    await db.init_pool()
    try:
        lead = await db.get_lead_by_phone(TELEFONO) or {"phone": TELEFONO}
        txt = encuesta.texto(lead)
        print(f"Кому: …{TELEFONO[-4:]}\nТекст: {txt}")
        if "--send" not in argv:
            print("Сухой прогон: ничего не отправлено.")
            return 0
        ok = await sender.send(TELEFONO, [txt])
        if ok:
            await db.log_event_meta(TELEFONO, encuesta.K_ENVIADA, {"event_date": encuesta.PRUEBA})
        print("Отправлено." if ok else "Wazzup не принял сообщение.")
        return 0 if ok else 1
    finally:
        await db.close_pool()


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
