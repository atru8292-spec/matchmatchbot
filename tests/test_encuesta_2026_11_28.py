"""Опрос после ивента включаем (владелица 2026-11-28: «сбор обратной связи важен, его надо вести»): в день после
ивента гостю — один опрос, без утреннего «cómo te fue ayer?»; в списке гостей для Ани — понятные даты."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

import db
import escalation
import scheduler
import sender
from zoneinfo import ZoneInfo

MX = ZoneInfo("America/Mexico_City")


def _settings(survey: str | None):
    base = {"event_active": "1", "event_date": "2026-12-09", "event_time": "8:30 PM",
            "event_address": "Zona Hotelera, Cancún"}
    if survey is not None:
        base["post_event_survey_enabled"] = survey
    return AsyncMock(side_effect=lambda keys: {k: base.get(k) for k in keys} if keys != scheduler.EVENT_KEYS
                     else {k: base.get(k) for k in keys})


@pytest.mark.asyncio
@pytest.mark.parametrize("survey,expect", [("1", 0), ("0", 1), (None, 1)])
async def test_checkin_skipped_when_survey_on(monkeypatch, survey, expect):
    monkeypatch.setattr(db, "get_settings", _settings(survey))
    monkeypatch.setattr(db, "get_scenario_template", AsyncMock(return_value="Hola! 🤍 cómo te fue ayer?"))
    recips = AsyncMock(return_value=[{"phone": "tg_1", "whatsapp_name": None, "name": None, "funnel_stage": "event_attended"}])
    monkeypatch.setattr(db, "event_recipients", recips)
    monkeypatch.setattr(db, "event_reminder_sent", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "log_event_reminder", AsyncMock())
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=set()))
    send = AsyncMock(return_value=1); monkeypatch.setattr(sender, "send", send)
    n = await scheduler.run_event_reminders(now=datetime(2026, 12, 10, 10, 30, tzinfo=MX).astimezone(timezone.utc))
    assert n == expect
    assert send.await_count == expect


@pytest.mark.asyncio
async def test_list_alert_has_clear_dates(monkeypatch):
    got = {}

    async def fake(text, kb=None, **kw):
        got["text"] = text
        return 1
    monkeypatch.setattr(escalation, "_send_business_alert", fake)
    await escalation.notify_encuesta_lista("2026-12-09", [{"phone": "tg_1", "nombre": "Juan"}])
    t = got["text"]
    assert "Опрос после ивента 9 декабря: уйдет 10 декабря в 12:00" in t
    assert "После ивента убери тех, кто не пришел" in t and "ё" not in t
