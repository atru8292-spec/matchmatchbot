"""Сброс тестового чата (2026-12-02: «сделай удобно Рите сбрасывать историю, понятно где-то»).

В боте для лидов: тестер пишет /reset → «Стереть?» с кнопками → «🗑 Да, стереть» стирает лида. Обычному лиду
/reset ничего не делает. В CRM: карточка тестового лида с isTest и POST /lead/{phone}/reset-test (настоящий → 403).
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import db
import main
import reset_prueba as rp
import tg_channel
from config import settings
from main import app
from mini_auth import require_admin
from tests.test_tg_lead_2026_11_25 import _post, _upd, hook  # noqa: F401  (фикстура)

TESTER = "tg_777"


@pytest.fixture
def tg(monkeypatch):
    rp._pending.clear()
    sent = AsyncMock()
    monkeypatch.setattr(tg_channel, "send_text", sent)
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset({TESTER})))
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": TESTER}))
    monkeypatch.setattr(db, "reset_lead_history", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    return sent


def _texts(sent) -> list[str]:
    return [c.args[1] for c in sent.await_args_list]


# ── бот ──

def _upd_from(text: str) -> dict:
    return _upd(text=text)


async def _say(text: str) -> bool:
    """Сообщение тестера напрямую в handle_tg и дождаться фонового сброса."""
    handled = await rp.handle_tg(_upd_from(text), 777)
    for t in list(rp._tasks):
        await t
    return handled


def test_reset_command_asks_not_ingested(hook, tg):
    _post(hook, _upd(text="/reset"))
    assert _texts(tg) == [rp.ASK] and tg.await_args.args[2]["keyboard"][0][0]["text"] == rp.CONFIRM
    db.reset_lead_history.assert_not_awaited()
    hook.ingest.assert_not_awaited()          # служебные сообщения боту и в базу не идут


@pytest.mark.asyncio
async def test_confirm_deletes(hook, tg):
    assert await _say("/reset") and await _say(rp.CONFIRM)
    db.reset_lead_history.assert_awaited_once_with(TESTER)
    assert _texts(tg)[-1] == rp.DONE and tg.await_args.args[2] == {"remove_keyboard": True}


@pytest.mark.asyncio
async def test_cancel_keeps_history(hook, tg):
    assert await _say("/reset") and await _say(rp.CANCEL)
    db.reset_lead_history.assert_not_awaited()
    assert _texts(tg)[-1] == rp.KEPT


def test_confirm_without_reset_is_normal_message(hook, tg):
    # «Да, стереть» без /reset перед ним — обычное сообщение, ничего не стираем
    _post(hook, _upd(text=rp.CONFIRM))
    db.reset_lead_history.assert_not_awaited()
    hook.ingest.assert_awaited_once()


def test_other_text_after_reset_goes_to_bot(hook, tg):
    _post(hook, _upd(text="/reset"))
    _post(hook, _upd(text="hola"))
    db.reset_lead_history.assert_not_awaited()
    assert hook.ingest.await_args.args[0].user_text == "hola"


def test_not_a_tester_reset_does_nothing(hook, tg, monkeypatch):
    monkeypatch.setattr(settings, "tg_lead_open", True)
    _post(hook, _upd(text="/reset", **{"from": {"id": 555, "is_bot": False, "first_name": "Juan"},
                                       "chat": {"id": 555, "type": "private"}}))
    tg.assert_not_awaited()
    db.reset_lead_history.assert_not_awaited()
    hook.ingest.assert_not_awaited()          # команды, кроме /start, бот и раньше пропускал (normalize_update)


@pytest.mark.asyncio
async def test_reset_failure_tells_tester(hook, tg, monkeypatch):
    monkeypatch.setattr(db, "reset_lead_history", AsyncMock(side_effect=RuntimeError("db caída")))
    err = AsyncMock()
    monkeypatch.setattr(rp.escalation, "notify_error", err)
    await _say("/reset")
    await _say(rp.CONFIRM)
    assert _texts(tg)[-1] == rp.FAILED
    err.assert_awaited_once()


@pytest.mark.asyncio
async def test_reset_waits_for_bot_reply(tg):
    # бот еще отвечает (залп держит блокировку) — сброс ждет, потом стирает
    import asyncio
    lock = rp._burst_lock(TESTER)
    await lock.acquire()
    task = asyncio.create_task(rp.reset(TESTER, "x"))
    await asyncio.sleep(0.01)
    db.reset_lead_history.assert_not_awaited()
    lock.release()
    await task
    db.reset_lead_history.assert_awaited_once_with(TESTER)


@pytest.mark.asyncio
async def test_crm_test_number_event_deleted_and_stored_key_used(monkeypatch):
    # номер из «Тестовых номеров» CRM (не ENV): событие удаляется; лид лежит как wa_52…, сброс по wa_521…
    import gcal
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset({"wa_5215511112222"})))
    lead = {"phone": "wa_525511112222", "videocall_event_id": "ev9",
            "extra_data": {"videocall_calendar": "cal@x"}}
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
    monkeypatch.setattr(db, "reset_lead_history", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    cancel = AsyncMock()
    monkeypatch.setattr(gcal, "cancel_event", cancel)
    res = await rp.reset("wa_5215511112222", "x")
    cancel.assert_awaited_once_with("ev9", "cal@x")
    db.reset_lead_history.assert_awaited_once_with("wa_525511112222")
    assert res == {"hadHistory": True, "calendarEventDeleted": "ev9"}


@pytest.mark.asyncio
async def test_reset_refuses_real_lead(monkeypatch):
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset({TESTER})))
    monkeypatch.setattr(db, "reset_lead_history", AsyncMock())
    with pytest.raises(rp.NotATestLead):
        await rp.reset("tg_555", "x")
    db.reset_lead_history.assert_not_awaited()


@pytest.mark.asyncio
async def test_menu_only_for_testers(monkeypatch):
    monkeypatch.setattr(settings, "tg_lead_bot_token", "123:abc")
    monkeypatch.setattr(settings, "tg_lead_testers", "777,888")
    call = AsyncMock()
    monkeypatch.setattr(tg_channel, "_call", call)
    await rp.set_tester_menu()
    scopes = sorted(c.args[1]["scope"]["chat_id"] for c in call.await_args_list)
    assert scopes == [777, 888] and all(c.args[0] == "setMyCommands" for c in call.await_args_list)


# ── CRM ──

@pytest.fixture
def crm(monkeypatch):
    app.dependency_overrides[require_admin] = lambda: {"id": 1, "username": "rita"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset({TESTER})))
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": TESTER}))
    monkeypatch.setattr(db, "reset_lead_history", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_crm_card_reset(crm):
    r = crm.post(f"/api/mini/lead/{TESTER}/reset-test")
    assert r.status_code == 200 and r.json()["hadHistory"] is True
    db.reset_lead_history.assert_awaited_once_with(TESTER)
    assert db.log_manager_action.call_args.args[2] == "@rita"


def test_crm_card_reset_real_lead_403(crm):
    assert crm.post("/api/mini/lead/tg_555/reset-test").status_code == 403
    db.reset_lead_history.assert_not_awaited()


@pytest.mark.asyncio
async def test_is_test_flag():
    import mini_api
    assert mini_api._serialize_lead_detail({"phone": TESTER}, None, [], is_test=True)["isTest"] is True
    assert mini_api._serialize_lead_detail({"phone": "tg_555"}, None, [])["isTest"] is False
