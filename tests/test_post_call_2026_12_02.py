"""«Как прошел созвон?» в Telegram после звонка (Рита 2026-12-02): итог, задача (срок, свой текст, без задачи),
смена этапа. Язык — как в CRM у этого человека."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import crm_calls_api
import crm_leads_api
import db
import escalation
import post_call as pc

NOW = datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc)             # 15:00 Мехико
CALL_AT = datetime(2026, 12, 2, 19, 0, tzinfo=timezone.utc)         # 13:00 Мехико
RITA = 7421556718
LEAD = {"phone": "tg_1", "name": "Juan", "interest": "agency", "extra_data": {"videocall_assignee": "Рита"}}


@pytest.fixture
def tg(monkeypatch):
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(escalation, "_send_telegram", sent)
    monkeypatch.setattr(db, "get_setting", AsyncMock(return_value=None))
    monkeypatch.setattr(db, "set_setting", AsyncMock())
    monkeypatch.setattr(db, "claim_setting", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "has_call_outcome_near", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "calls_to_ask", AsyncMock(return_value=[
        {"phone": "tg_1", "name": "Juan", "videocall_at": CALL_AT, "assignee": "Рита", "owner": None}]))
    pc._waiting.clear()
    pc._done_msgs.clear()
    return sent


# ── вопрос ──

async def test_asks_who_ran_the_call(tg):
    assert await pc.run(NOW) == 1
    chat, text, kb = tg.await_args.args[1], tg.await_args.args[2], tg.await_args.args[3]
    assert chat == str(RITA) and text == "📞 Как прошел созвон с Juan (13:00)?"
    labels = [b["text"] for row in kb["inline_keyboard"] for b in row]
    assert labels[:5] == ["Купил", "Думает", "Не купил", "Не пришел", "Перенесли"]
    db.calls_to_ask.assert_awaited_once_with(NOW - pc.LOOKBACK, NOW - pc.ASK_AFTER)


async def test_no_ask_when_outcome_already_marked(tg):
    db.has_call_outcome_near.return_value = True
    assert await pc.run(NOW) == 0
    tg.assert_not_awaited()


async def test_asked_once(tg):
    db.claim_setting.return_value = False
    assert await pc.run(NOW) == 0
    tg.assert_not_awaited()


async def test_not_delivered_retried_later(tg):
    tg.return_value = False            # Рита не нажала Start
    assert await pc.run(NOW) == 0
    db.set_setting.assert_awaited_once()
    assert db.set_setting.await_args.args[1] == "0"


async def test_owner_when_no_assignee_and_english(tg):
    db.calls_to_ask.return_value = [{"phone": "tg_1", "name": "Juan", "videocall_at": CALL_AT,
                                     "assignee": None, "owner": "Аня"}]
    db.get_setting.return_value = "en"
    await pc.run(NOW)
    assert tg.await_args.args[1] == "6757251513"
    assert tg.await_args.args[2] == "📞 How did the call with Juan go (13:00)?"


async def test_nobody_to_ask(tg):
    db.calls_to_ask.return_value = [{"phone": "tg_1", "name": "Juan", "videocall_at": CALL_AT,
                                     "assignee": None, "owner": None}]
    assert await pc.run(NOW) == 0
    tg.assert_not_awaited()


# ── кнопки ──

@pytest.fixture
def btn(tg, monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=dict(LEAD)))
    monkeypatch.setattr(crm_calls_api, "record_outcome", AsyncMock(return_value={"id": 5}))
    monkeypatch.setattr(crm_leads_api, "change_stage", AsyncMock(return_value=True))
    task = {"id": 77, "title": "Узнать, что решил", "due_at": datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(db, "create_lead_task", AsyncMock(return_value=task))
    monkeypatch.setattr(db, "update_task", AsyncMock(return_value={**task, "title": "Позвонить в пятницу"}))
    monkeypatch.setattr(db, "delete_task", AsyncMock(return_value=True))
    edit = AsyncMock()
    monkeypatch.setattr(pc, "_edit", edit)
    return edit


FRM = {"id": RITA, "username": "rita"}


async def _press(data: str) -> str:
    return await pc.handle_callback(RITA, 10, FRM, data, "@rita")


async def test_thinking_records_and_creates_followup_in_2_days(btn):
    assert await _press("pc:o:t:tg_1") == "Думает"
    crm_calls_api.record_outcome.assert_awaited_once()
    assert crm_calls_api.record_outcome.await_args.args[1] == "thinking"
    assert crm_calls_api.record_outcome.await_args.kwargs["by"] == "Рита"
    args, kw = db.create_lead_task.await_args
    assert args == ("tg_1", "Узнать, что решил") and kw["assignee"] == "Рита"
    due = kw["due_at"]
    assert due.tzinfo is not None and due.hour == 18
    text = btn.await_args.args[2]
    assert text.startswith("✅ Juan: думает.") and "Задача: Узнать, что решил" in text


async def test_bought_no_auto_task(btn):
    await _press("pc:o:b:tg_1")
    db.create_lead_task.assert_not_awaited()
    text = btn.await_args.args[2]
    assert "Без задачи." in text and "Сумму и оплату внеси в CRM." in text


async def test_change_days(btn):
    await _press("pc:d:7.77.t:tg_1")
    db.update_task.assert_awaited_once()
    assert db.update_task.await_args.args[0] == 77


async def test_days_without_task_creates_one(btn):
    await _press("pc:d:1.0.b:tg_1")
    db.update_task.assert_not_awaited()
    assert db.create_lead_task.await_args.args[1] == "Отправить договор и детали"


async def test_drop_task(btn):
    await _press("pc:x:77.t:tg_1")
    db.delete_task.assert_awaited_once_with(77)
    assert "Без задачи." in btn.await_args.args[2]


async def test_own_text(btn, tg):
    await _press("pc:w:77.t:tg_1")
    assert "Напиши текст задачи для Juan" in tg.await_args.args[2]
    assert await pc.on_text(RITA, RITA, "Позвонить в пятницу")
    db.update_task.assert_awaited_once_with(77, title="Позвонить в пятницу")
    assert "Позвонить в пятницу" in tg.await_args.args[2]
    assert not await pc.on_text(RITA, RITA, "еще текст")      # больше не ждем


async def test_stage_menu_and_change(btn, tg):
    await _press("pc:s:m:tg_1")
    labels = [r[0]["text"] for r in tg.await_args.args[3]["inline_keyboard"]]
    assert "Не купил" in labels and "Новый" not in labels
    assert await _press("pc:s:lost:tg_1") == "Не купил"
    crm_leads_api.change_stage.assert_awaited_once()
    assert crm_leads_api.change_stage.await_args.args[1] == "lost"
    assert crm_leads_api.change_stage.await_args.kwargs["source"] == "telegram"


async def test_lead_gone(btn):
    db.get_lead_by_phone.return_value = None
    await _press("pc:o:t:tg_1")
    crm_calls_api.record_outcome.assert_not_awaited()
    assert btn.await_args.args[2] == "Этого лида уже нет в CRM."


async def test_callback_data_fits_telegram_limit():
    kb = pc._after_kb("wa_5215512345678", 1234567, "not_bought", "ru")
    for row in kb["inline_keyboard"]:
        for b in row:
            assert len(b.get("callback_data", "").encode()) <= 64


def test_due_in_is_18_cdmx():
    d = pc.due_in(2, datetime(2026, 12, 2, 23, 30, tzinfo=timezone.utc))     # 17:30 Мехико, 2 дек
    loc = d.astimezone(pc.CDMX)
    assert (loc.day, loc.hour) == (4, 18)


# ── язык из CRM ──

def test_save_lang_endpoint(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    from mini_auth import require_admin
    app.dependency_overrides[require_admin] = lambda: {"id": RITA}
    save = AsyncMock()
    monkeypatch.setattr(pc, "save_lang", save)
    try:
        c = TestClient(app)
        assert c.put("/api/mini/me/lang", json={"lang": "en"}).status_code == 200
        save.assert_awaited_once_with(RITA, "en")
        assert c.put("/api/mini/me/lang", json={"lang": "de"}).status_code == 422
    finally:
        app.dependency_overrides.clear()


# ── менеджер-бот ──

async def test_manager_bot_routes_button(monkeypatch):
    import manager_bot as mb
    monkeypatch.setattr(mb, "is_admin", lambda uid: True)
    handle = AsyncMock(return_value="Думает")
    monkeypatch.setattr(pc, "handle_callback", handle)
    answer = AsyncMock()
    monkeypatch.setattr(mb, "_answer_callback", answer)
    await mb.handle_update({"callback_query": {"id": "c1", "from": FRM, "data": "pc:o:t:tg_1",
                                               "message": {"message_id": 10, "chat": {"id": RITA}}}})
    handle.assert_awaited_once()
    answer.assert_awaited_once_with("c1", "Думает")


async def test_manager_bot_stranger_cannot_press(monkeypatch):
    import manager_bot as mb
    monkeypatch.setattr(mb, "is_admin", lambda uid: False)
    handle = AsyncMock()
    monkeypatch.setattr(pc, "handle_callback", handle)
    monkeypatch.setattr(mb, "_answer_callback", AsyncMock())
    await mb.handle_update({"callback_query": {"id": "c1", "from": {"id": 5}, "data": "pc:o:t:tg_1",
                                               "message": {"message_id": 10, "chat": {"id": 5}}}})
    handle.assert_not_awaited()


async def test_manager_bot_own_text_goes_to_task(monkeypatch):
    import manager_bot as mb
    monkeypatch.setattr(mb, "is_admin", lambda uid: True)
    on_text = AsyncMock(return_value=True)
    monkeypatch.setattr(pc, "on_text", on_text)
    reply = AsyncMock()
    monkeypatch.setattr(mb, "_reply", reply)
    await mb.handle_update({"message": {"from": FRM, "chat": {"id": RITA}, "text": "Позвонить в пятницу"}})
    on_text.assert_awaited_once_with(RITA, RITA, "Позвонить в пятницу")
    reply.assert_not_awaited()                                   # не «помощь бота»


async def test_double_tap_records_once(btn):
    pc._done_msgs.clear()
    await _press("pc:o:t:tg_1")
    await _press("pc:o:t:tg_1")
    crm_calls_api.record_outcome.assert_awaited_once()
    db.create_lead_task.assert_awaited_once()
