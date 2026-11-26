"""Ежедневная техсводка админам в Telegram (этап 4 плана качества, 2026-11-26): то, что раньше ломалось тихо.

Раз в сутки после 9:00 по Мехико (и на паузе бота — лидам ничего не уходит):
- расход OpenAI за вчера: бот (counter:rag_cost_usd) и платные тесты (counter:test_cost_usd);
- факты базы знаний, у которых срок (valid_to) кончается в ближайшие 7 дней или вчера кончился;
- ивент включён и впереди, а её описание ивента не работает (greeting_event / event_what отфильтрованы:
  так 2026-11-26 бот про Канкун называл только дату).
Отметка «уже отправлено»: app_settings tech_report_sent:<дата>.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import db
import escalation
import interes
import knowledge

logger = logging.getLogger("matchmatch.tech_report")

CDMX = ZoneInfo("America/Mexico_City")
SEND_HOUR = 9
EXPIRY_DAYS = 7
EVENT_CORE = ("greeting_event", "event_what")


async def _amount(name: str, day) -> float:
    key = f"counter:{name}:{day.isoformat()}"
    raw = (await db.get_settings([key])).get(key)
    try:
        return float(raw) if raw else 0.0
    except ValueError:
        return 0.0


async def build(now: datetime | None = None) -> str:
    local = (now or datetime.now(timezone.utc)).astimezone(CDMX)
    today, ayer = local.date(), local.date() - timedelta(days=1)
    lines = [f"📊 Техсводка {today.isoformat()}",
             f"OpenAI за вчера: бот ${await _amount('rag_cost_usd', ayer):.2f}, "
             f"тесты ${await _amount('test_cost_usd', ayer):.2f}"]
    rows = await db._get_pool().fetch(
        "SELECT id, valid_to FROM knowledge WHERE activo AND valid_to IS NOT NULL "
        "AND valid_to BETWEEN $1 AND $2 ORDER BY valid_to, id", ayer, today + timedelta(days=EXPIRY_DAYS))
    if rows:
        lines.append("⏳ Факты базы знаний с истекающим сроком (после него бот их не использует):")
        lines += [f"  • {r['id']} — до {r['valid_to'].isoformat()}" for r in rows[:15]]
        if len(rows) > 15:
            lines.append(f"  …и ещё {len(rows) - 15}")
    settings = await db.get_settings(["event_active", "event_date", "event_address", "event_start",
                                      "event_theme_phrase", "event_link", "event_price_nonmember"])
    if interes.evento_vigente(settings):
        usable = {r["id"] for r in knowledge.usable(await knowledge.records(), settings, today.isoformat())}
        faltan = [x for x in EVENT_CORE if x not in usable]
        if faltan:
            lines.append(f"⚠️ Ивент включён, но описание ивента не работает ({', '.join(faltan)}) — "
                         "бот расскажет только дату и место")
        if not (settings.get("event_start") or "").strip():
            lines.append("ℹ️ У ивента нет времени начала — на «a qué hora» бот отвечает «aun no tengo la hora»")
    return "\n".join(lines)


async def run(now: datetime | None = None) -> bool:
    """Отправить сводку, если сегодня ещё не отправляли и уже ≥ 9:00 по Мехико. True — отправили."""
    local = (now or datetime.now(timezone.utc)).astimezone(CDMX)
    if local.hour < SEND_HOUR:
        return False
    flag = f"tech_report_sent:{local.date().isoformat()}"
    if (await db.get_settings([flag])).get(flag):
        return False
    text = await build(now)
    await escalation.notify_tech_report(text)
    await db.set_setting(flag, "1")
    logger.info("техсводка отправлена: %s", flag)
    return True
