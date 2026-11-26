"""Этап 4 (2026-11-26): «нет денег у OpenAI» — сразу алерт без повторов; ежедневная техсводка."""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

import ai
import ai_conversation as rag
import db
import escalation
import knowledge
import tech_report


def _resp(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://api.openai.com/v1/x"))


QUOTA = {"error": {"code": "insufficient_quota", "type": "insufficient_quota", "message": "You exceeded your quota"}}
RATE = {"error": {"code": "rate_limit_exceeded", "type": "requests", "message": "Rate limit"}}


def test_is_quota_error():
    assert ai.is_quota_error(_resp(429, QUOTA))
    assert not ai.is_quota_error(_resp(429, RATE))
    assert not ai.is_quota_error(_resp(500, QUOTA))


@pytest.mark.asyncio
async def test_quota_no_retry_and_alert(monkeypatch):
    calls = []

    class Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k):
            calls.append(1)
            return _resp(429, QUOTA)
    monkeypatch.setattr(ai.httpx, "AsyncClient", Client)
    alert = AsyncMock()
    monkeypatch.setattr(escalation, "notify_openai_quota", alert)
    with pytest.raises(httpx.HTTPStatusError):
        await ai._openai_post("https://api.openai.com/v1/x", {}, timeout=5, max_retries=3)
    assert len(calls) == 1 and alert.await_count == 1


def test_quota_reason_and_not_retryable():
    e = httpx.HTTPStatusError("x", request=httpx.Request("POST", "https://a"), response=_resp(429, QUOTA))
    assert "кончились деньги" in rag.motivo_tecnico(e)
    assert rag._retryable(e) is False
    e2 = httpx.HTTPStatusError("x", request=httpx.Request("POST", "https://a"), response=_resp(429, RATE))
    assert rag._retryable(e2) is True


class _Pool:
    def __init__(self, rows): self.rows = rows
    async def fetch(self, *a): return self.rows


@pytest.mark.asyncio
async def test_report_content(monkeypatch):
    vals = {"counter:rag_cost_usd:2026-11-25": "0.70", "counter:test_cost_usd:2026-11-25": "2.5",
            "event_active": "1", "event_date": "2099-12-09", "event_address": "Cancún", "event_start": ""}
    monkeypatch.setattr(db, "get_settings", AsyncMock(side_effect=lambda keys: {k: vals.get(k) for k in keys}))
    monkeypatch.setattr(db, "_get_pool", lambda: _Pool([{"id": "event_city", "valid_to": date(2026, 12, 9)}]))
    monkeypatch.setattr(knowledge, "records", AsyncMock(return_value=[]))
    monkeypatch.setattr(knowledge, "usable", lambda recs, s, t: [{"id": "event_what"}])
    text = await tech_report.build(datetime(2026, 11, 26, 16, 0, tzinfo=timezone.utc))
    assert "бот $0.70" in text and "тесты $2.50" in text
    assert "event_city — до 2026-12-09" in text
    assert "greeting_event" in text and "описание ивента не работает" in text
    assert "нет времени начала" in text


@pytest.mark.asyncio
async def test_report_once_per_day_after_9(monkeypatch):
    sent = AsyncMock()
    monkeypatch.setattr(escalation, "notify_tech_report", sent)
    monkeypatch.setattr(tech_report, "build", AsyncMock(return_value="x"))
    store = {}
    monkeypatch.setattr(db, "get_settings", AsyncMock(side_effect=lambda keys: {k: store.get(k) for k in keys}))
    monkeypatch.setattr(db, "set_setting", AsyncMock(side_effect=lambda k, v: store.__setitem__(k, v)))
    early = datetime(2026, 11, 26, 13, 0, tzinfo=timezone.utc)     # 7:00 по Мехико
    late = datetime(2026, 11, 26, 16, 0, tzinfo=timezone.utc)      # 10:00 по Мехико
    assert await tech_report.run(early) is False
    assert await tech_report.run(late) is True
    assert await tech_report.run(late) is False
    assert sent.await_count == 1
