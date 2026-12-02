"""Бот записал на звонок → человек в «Лидах» (сделка в работе), 2026-12-02: «вместо сделки там лиды… и чтобы
через бота все автоматом». Перенос звонка новую не заводит."""
from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

import booking
import db
import deals
import tests.agenda_stub as st
from tests.test_agente_2026_10_26 import AGENTE


@pytest.fixture
def cal(monkeypatch):
    lead = {"phone": "wa_5215500000006", "name": "Juan", "interest": "event"}
    c = st.Calendario(monkeypatch, lead)
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value=AGENTE))
    rec = AsyncMock()
    monkeypatch.setattr(deals, "record_result_safe", rec)
    return lead, rec


@pytest.mark.asyncio
async def test_booked_call_adds_lead(cal):
    lead, rec = cal
    when = datetime(2026, 10, 27, 10, 0, tzinfo=booking.CDMX)
    res = await booking.resolve_and_book(lead, when.isoformat(), st.NOW, tipo="evento")
    assert res.outcome == booking.Outcome.BOOKED
    rec.assert_awaited_once()
    args, kw = rec.await_args
    assert args == ("wa_5215500000006",) and kw["result"] == "open" and kw["product"] == "event"
    assert kw["source"] == "bot" and kw["owner"] == res.assignee


@pytest.mark.asyncio
async def test_vague_time_adds_nothing(cal):
    lead, rec = cal
    res = await booking.resolve_and_book(lead, None, st.NOW)
    assert res.outcome == booking.Outcome.VAGUE
    rec.assert_not_awaited()
