"""Календарь в обе стороны (документ Риты, владелица 2026-11-28): Аня переносит или удаляет звонок прямо в Google
Календаре — CRM узнает.

Каждые 10 минут (цикл напоминаний о звонках) сверяем будущие звонки с их событиями:
- события нет в календаре две сверки подряд → в CRM снимаем звонок, этап «Подходит» (если был «Созвон назначен»);
  много пропавших разом — это доступ к календарю: ничего не трогаем, алерт разработке;
- событие передвинули → в CRM новое время, напоминание и подтверждение — заново на новое время; команде уведомление.
Лиду бот ничего не пишет: звонок двигал человек, лида предупреждает он. Ошибка Google — пропуск (не трогаем бронь).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import db
import escalation
import gcal
from config import settings

logger = logging.getLogger("matchmatch.calsync")

EVERY = timedelta(minutes=10)
TOLERANCE = timedelta(minutes=1)      # меньше минуты — та же бронь
AHEAD = timedelta(minutes=10)         # звонок идет или уже прошел — не трогаем (Аня могла убрать событие после)
FUSE = 3                              # столько «не нашлось» за раз — скорее нет доступа к календарю: не трогаем
_last_run: datetime | None = None
_missing: dict[str, int] = {}         # событие не нашлось: сколько прогонов подряд (снимаем на втором)


def _start_of(ev: dict) -> datetime | None:
    raw = (ev.get("start") or {}).get("dateTime")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def run(now: datetime | None = None) -> int:
    """Сверка будущих звонков с календарем. Вернуть, сколько броней поменяли."""
    global _last_run
    now = now or datetime.now(timezone.utc)
    if _last_run and now - _last_run < EVERY:
        return 0
    _last_run = now
    if not gcal.is_configured() or not (settings.google_calendar_id or "").strip():
        return 0
    calls = [ld for ld in await db.upcoming_booked_calls(now + AHEAD)]
    found: dict[str, dict] = {}
    missing: list[dict] = []
    for ld in calls:
        try:
            ev = await asyncio.to_thread(gcal.get_event_sync, ld["videocall_event_id"], ld.get("videocall_calendar"))
        except Exception:
            logger.exception("calsync [%s]: календарь не прочитался — пропуск", ld["phone"])
            continue
        if ev is None or ev.get("status") == "cancelled":
            missing.append(ld)
        else:
            found[ld["phone"]] = ev
    # предохранитель: много пропавших разом — это доступ к календарю, а не Аня удалила звонки
    if len(missing) >= FUSE or (missing and not found and len(missing) >= 2):
        logger.error("calsync: не нашлось %d событий из %d — не трогаю брони", len(missing), len(calls))
        await escalation.notify_error("calsync.fuse", f"не нашлось {len(missing)} событий звонков из {len(calls)}: "
                                                      "похоже, нет доступа к календарю — брони не трогала")
        return 0
    seen = {ld["videocall_event_id"] for ld in missing}
    for k in list(_missing):
        if k not in seen:
            _missing.pop(k, None)               # нашлось или бронь другая — счет заново
    changed = 0
    for ld in missing:
        ev_id = ld["videocall_event_id"]
        _missing[ev_id] = _missing.get(ev_id, 0) + 1
        if _missing[ev_id] < 2:
            continue                           # первый раз не нашлось — ждем следующей сверки
        try:
            if await db.drop_videocall_if_same(ld["phone"], ev_id, ld["videocall_at"]):
                _missing.pop(ev_id, None)
                if ld.get("funnel_stage") == "videocall_set":
                    await db.set_funnel_stage(ld["phone"], "qualified", {"reason": "evento_no_encontrado_en_calendario"})
                await db.log_manager_action(ld["phone"], "calendar_sync", "calendar", meta={"action": "deleted"})
                await escalation.notify_calendar_change(ld, None)
                changed += 1
        except Exception as e:
            logger.exception("calsync [%s]: не обновилось", ld["phone"])
            await escalation.notify_error("calsync", repr(e), ld["phone"])
    for ld in calls:
        ev = found.get(ld["phone"])
        start = _start_of(ev) if ev else None
        old = _utc(ld["videocall_at"])
        if not start or abs(start - old) <= TOLERANCE:
            continue
        try:
            if await db.move_videocall(ld["phone"], start, ld["videocall_event_id"], ld["videocall_at"]):
                await db.log_manager_action(ld["phone"], "calendar_sync", "calendar",
                                            meta={"action": "moved", "from": old.isoformat(), "to": start.isoformat()})
                await escalation.notify_calendar_change(ld, start)
                changed += 1
        except Exception as e:
            logger.exception("calsync [%s]: не обновилось", ld["phone"])
            await escalation.notify_error("calsync", repr(e), ld["phone"])
    if changed:
        logger.info("calsync: изменено броней %d", changed)
    return changed
