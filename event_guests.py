"""Гости ивента (CRM, 2026-11-27): кто идёт на текущий ивент.

Хранение без новой таблицы: leads.extra_data.event_guests[<дата ивента ГГГГ-ММ-ДД>] =
{status, by, at, note}. У каждого ивента свой список (ключ — дата), прошлые остаются в истории.
Мест на ивенте не всегда 30 — число задаёт команда (app_settings.event_capacity), пусто = не считаем.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import db
import escalation

logger = logging.getLogger("matchmatch.event_guests")

# Статусы по порядку «воронки гостя». Места занимают going/paid/attended.
STATUSES = ("invited", "maybe", "going", "paid", "attended", "declined")
TAKES_SEAT = frozenset({"going", "paid", "attended"})
CAPACITY_KEY = "event_capacity"


async def current_event_date() -> str:
    """Дата текущего ивента из настроек ('' — ивента нет)."""
    s = await db.get_settings(["event_date"])
    return (s.get("event_date") or "").strip()


def parse_capacity(raw: str | None) -> int | None:
    """'30' → 30; пусто/мусор/0 → None (мест не считаем)."""
    try:
        n = int(str(raw or "").strip())
    except ValueError:
        return None
    return n if 0 < n <= 10000 else None


async def mark(phone: str, status: str | None, *, by: str | None, note: str | None = None,
               event_date: str | None = None) -> bool:
    """Поставить лиду статус гостя текущего ивента (None — убрать из списка). Вернуть, найден ли лид."""
    date = event_date or await current_event_date()
    if not date:
        raise ValueError("no event date")
    if status is None:
        return await db.set_event_guest(phone, date, None)
    if status not in STATUSES:
        raise ValueError(f"unknown guest status {status!r}")
    guest = {"status": status, "by": by, "at": datetime.now(timezone.utc).isoformat()}
    if note:
        guest["note"] = note[:300]
    return await db.set_event_guest(phone, date, guest)


async def paid_automatically(phone: str, source: str) -> None:
    """Оплата ивента подтверждена (кнопка/Stripe) → лид в списке гостей как «оплатил».
    Не критично: сбой не ломает подтверждение оплаты — лог + алерт, вписать можно руками в CRM."""
    try:
        if not await current_event_date():
            return
        await mark(phone, "paid", by=f"оплата ({source})")
    except Exception as e:
        logger.exception("event guest paid mark failed: %s", phone)
        await escalation.notify_error("event_guests.paid", repr(e), phone)
