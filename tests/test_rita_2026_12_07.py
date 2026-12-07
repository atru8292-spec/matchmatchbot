"""Тест Риты 2026-12-07: «8 seconds between responses is too long», «I switched to bot replies, but bot isn't continuing
the conversation until HE replies», и неделю никто не знал, что ей не доходят сообщения бота «Лиды»."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

import db
import escalation
import main
import sender
from config import settings

PH = "tg_7421556718"
NOW = datetime.now(timezone.utc)


def test_telegram_pause_about_two_seconds():
    for text in ("ok", "x" * 400):
        for _ in range(50):
            assert 1.3 <= sender.compute_delay(text, tg=True) <= 2.4


@pytest.fixture
def release(monkeypatch):
    lead = {"phone": PH, "mode": "auto", "extra_data": {}}
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
    hist = [{"id": 1, "direction": "outbound", "text": "me pasas tu número?", "created_at": NOW},
            {"id": 2, "direction": "inbound", "text": "Ya mandé foto", "created_at": NOW},
            {"id": 3, "direction": "inbound", "text": "Hola??", "created_at": NOW}]
    monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=hist))
    reopen = AsyncMock(side_effect=lambda phone, ids: len(ids))
    monkeypatch.setattr(db, "reopen_inbound", reopen)
    deb = AsyncMock()
    monkeypatch.setattr(main, "debouncer", type("D", (), {"trigger": deb})())
    return lead, hist, reopen, deb


async def test_waiting_messages_go_through_normal_path(release):
    # не модель напрямую: сообщения снова «не обработаны» и идут обычным путем (пауза, фильтры, фото — как всегда)
    lead, hist, reopen, deb = release
    assert await main.continuar_tras_humano(PH) == 2
    assert sorted(reopen.await_args.args[1]) == [2, 3]
    assert deb.await_args.args[0] == PH


async def test_nothing_waiting_nothing_sent(release):
    lead, hist, reopen, deb = release
    hist.append({"id": 4, "direction": "outbound", "text": "gracias!", "created_at": NOW})
    assert await main.continuar_tras_humano(PH) == 0
    deb.assert_not_awaited()


@pytest.mark.parametrize("change", [{"mode": "manual"}, {"do_not_contact": True}])
async def test_not_when_bot_not_in_charge(release, change):
    lead, hist, reopen, deb = release
    lead.update(change)
    assert await main.continuar_tras_humano(PH) == 0
    deb.assert_not_awaited()


def test_resume_does_not_answer_old_messages(monkeypatch):
    # снятие «бот больше не пишет»: последнее сообщение может быть само «no me escribas» — не отвечаем
    from fastapi.testclient import TestClient
    from mini_auth import require_admin
    main.app.dependency_overrides[require_admin] = lambda: {"id": 1, "username": "rita"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "resume_lead", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    cont = AsyncMock()
    monkeypatch.setattr(main, "continuar_en_fondo", cont)
    try:
        assert TestClient(main.app).post(f"/api/mini/lead/{PH}/resume").status_code == 200
        cont.assert_not_called()
    finally:
        main.app.dependency_overrides.clear()


# ── сообщения бота «Лиды» не доходят до человека из команды ──

async def test_dev_told_once_a_day_who_does_not_get_messages(monkeypatch):
    monkeypatch.setattr(settings, "tg_manager_bot_token", "tok")
    monkeypatch.setattr(settings, "tg_alerts_chat_id", "1009982311")
    claim = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(db, "claim_setting", claim)
    sent = []
    real = escalation._send_telegram

    async def fake(token, chat_id, text, reply_markup=None):
        if chat_id == "7421556718":
            req = httpx.Request("POST", "https://api.telegram.org/x")
            resp = httpx.Response(400, json={"description": "Bad Request: chat not found"}, request=req)
            try:
                raise httpx.HTTPStatusError("400", request=req, response=resp)
            except httpx.HTTPStatusError:
                pass
            await escalation._no_llega(token, chat_id)
            return False
        sent.append((chat_id, text))
        return True
    monkeypatch.setattr(escalation, "_send_telegram", fake)
    await escalation._send_telegram("tok", "7421556718", "alert")
    await escalation._send_telegram("tok", "7421556718", "alert 2")
    assert len(sent) == 1 and sent[0][0] == "1009982311" and "Рита" in sent[0][1] and "Start" in sent[0][1]
    assert real is not None


async def test_real_send_reports_chat_not_found(monkeypatch):
    monkeypatch.setattr(settings, "tg_manager_bot_token", "tok")
    monkeypatch.setattr(settings, "tg_alerts_chat_id", "1009982311")
    told = AsyncMock()
    monkeypatch.setattr(escalation, "_no_llega", told)

    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json):
            req = httpx.Request("POST", url)
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"}, request=req)
    monkeypatch.setattr(escalation.httpx, "AsyncClient", lambda **kw: Client())
    assert await escalation._send_telegram("tok", "7421556718", "hola") is False
    told.assert_awaited_once_with("tok", "7421556718")


# ── лид пишет в чат, который ведет человек: алерт (Рита: «how/where am I alerted that I need to answer?») ──

async def test_manual_chat_message_alerts_team(monkeypatch):
    monkeypatch.setattr(db, "claim_setting", AsyncMock(side_effect=[True, False]))
    alert = AsyncMock()
    monkeypatch.setattr(escalation, "notify_manual_inbound", alert)
    await main._avisar_manual(PH, {"phone": PH}, "a que hora es la llamada?")
    await main._avisar_manual(PH, {"phone": PH}, "hola?")              # в те же полчаса — без второго алерта
    alert.assert_awaited_once()
    assert alert.await_args.args[1] == "a que hora es la llamada?"


async def test_manual_inbound_alert_text_and_button(monkeypatch):
    sent = AsyncMock(return_value=1)
    monkeypatch.setattr(escalation, "_send_business_alert", sent)
    await escalation.notify_manual_inbound({"phone": PH, "name": "Juan"}, "a que hora?")
    text, kb = sent.await_args.args[0], sent.await_args.args[1]
    assert text.startswith("💬 Лид написал, отвечаешь ты") and "a que hora?" in text
    assert any("release" in b.get("callback_data", "") for row in kb["inline_keyboard"] for b in row)
