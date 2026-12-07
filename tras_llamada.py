"""Ивент: был звонок, не оплатил — напоминания через 2 и через 5 дней со ссылкой на билет (вариант «б» Арины
2026-12-07: «Рита: if a lead is interested in an event, had a call, but hasn't paid yet — automated followups in 2 days,
in 5 days, 1 day before the event»). За день до ивента — обычное напоминание неоплатившим (scheduler, уже есть).

Кому: сделка «Ивент» на этапе «Был звонок, ждет оплаты» (итог звонка «Думает»). Чат может вести человек — напоминание
все равно уходит; ответ лида приходит команде алертом «Лид написал, отвечаешь ты». Только Telegram, не клиентам и не
«не писать», пока ивент впереди, с 10 до 20 по Мехико, каждое один раз. Опоздали (сервер лежал) — только последнее.
Тексты — вкладка «Фоллоу апы» (textos_auto: ev_tras_llamada_2 / ev_tras_llamada_5).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import db
import escalation
import interes
import sender
import textos_auto

logger = logging.getLogger("matchmatch.tras_llamada")

CDMX = ZoneInfo("America/Mexico_City")
DIAS = (5, 2)                      # от позднего к раннему: опоздали — только последнее
HOUR_FROM, HOUR_TO = 10, 20


def _enviados(extra, deal_id) -> dict:
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except ValueError:
            extra = {}
    return ((extra or {}).get("tras_llamada") or {}).get(str(deal_id)) or {}


def _bubbles(texto: str, nombre: str | None) -> list[str]:
    n = (nombre or "").strip().split(" ")[0] if (nombre or "").strip() else ""
    t = texto.replace("[имя]", n) if n else texto.replace("Hola [имя]!", "Hola!").replace(" [имя]", "")
    return [p.strip() for p in t.split("\n\n") if p.strip()]


async def run(now: datetime | None = None) -> int:
    """Шаг почасового тика. Вернуть, сколько напоминаний ушло."""
    now = now or datetime.now(timezone.utc)
    if not HOUR_FROM <= now.astimezone(CDMX).hour < HOUR_TO:
        return 0
    s = await db.get_settings(["event_active", "event_date"])
    if not interes.evento_vigente(s, now.astimezone(CDMX).date()):
        return 0
    done = 0
    for r in await db.deals_esperando_pago():
        try:
            desde = r["stage_changed_at"]
            if desde.tzinfo is None:
                desde = desde.replace(tzinfo=timezone.utc)
            enviados = _enviados(r.get("extra_data"), r["id"])
            dia = next((d for d in DIAS if now - desde >= timedelta(days=d)), None)
            if dia is None or str(dia) in enviados or (dia == 2 and "5" in enviados):
                continue
            texto = await textos_auto.get(f"ev_tras_llamada_{dia}")
            if not texto:
                continue
            await db.marcar_tras_llamada(r["phone"], r["id"], dia)    # до отправки: не шлем дважды
            if await sender.send(r["phone"], _bubbles(texto, r.get("name")), allow_repeat_links=True):
                done += 1
            if dia == 5 and "2" not in enviados:
                await db.marcar_tras_llamada(r["phone"], r["id"], 2)   # опоздали — раннее уже не шлем
        except Exception as e:
            logger.exception("напоминание после звонка не ушло [%s]", r.get("phone"))
            await escalation.notify_error("tras_llamada.run", repr(e), r.get("phone"))
    return done
