"""Календарь в обе стороны (2026-11-28): звонок удалили или передвинули в Google Календаре — CRM узнает."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import calsync
import db
import escalation
import gcal

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
CALL = NOW + timedelta(hours=5)


@pytest.fixture
def env(monkeypatch):
    calsync._last_run = None
    calsync._missing.clear()
    monkeypatch.setattr(calsync.settings, "google_calendar_id", "anya@cal")
    monkeypatch.setattr(gcal, "is_configured", lambda: True)
    monkeypatch.setattr(db, "upcoming_booked_calls", AsyncMock(return_value=[
        {"phone": "tg_1", "name": "Juan", "videocall_at": CALL, "videocall_event_id": "ev1", "videocall_calendar": "c",
         "funnel_stage": "videocall_set"}]))
    m = {k: AsyncMock(return_value=True) for k in ("clear", "stage", "move", "log", "alert", "err")}
    monkeypatch.setattr(db, "drop_videocall_if_same", m["clear"])
    monkeypatch.setattr(db, "set_funnel_stage", m["stage"])
    monkeypatch.setattr(db, "move_videocall", m["move"])
    monkeypatch.setattr(db, "log_manager_action", m["log"])
    monkeypatch.setattr(escalation, "notify_calendar_change", m["alert"])
    monkeypatch.setattr(escalation, "notify_error", m["err"])
    return m


def _ev(monkeypatch, ev=None, exc=None):
    def get(eid, cal):
        if exc:
            raise exc
        return ev
    monkeypatch.setattr(gcal, "get_event_sync", get)


@pytest.mark.asyncio
async def test_deleted_in_calendar_two_strikes(env, monkeypatch):
    _ev(monkeypatch, None)
    assert await calsync.run(NOW) == 0                                  # первый раз — ждем
    env["clear"].assert_not_awaited()
    assert await calsync.run(NOW + timedelta(minutes=11)) == 1
    env["clear"].assert_awaited_once_with("tg_1", "ev1", CALL)
    assert env["stage"].call_args.args[1] == "qualified" and env["alert"].call_args.args[1] is None


@pytest.mark.asyncio
async def test_cancelled_status(env, monkeypatch):
    _ev(monkeypatch, {"status": "cancelled"})
    await calsync.run(NOW)
    assert await calsync.run(NOW + timedelta(minutes=11)) == 1 and env["clear"].await_count == 1


@pytest.mark.asyncio
async def test_moved_in_calendar(env, monkeypatch):
    new = CALL + timedelta(days=1)
    _ev(monkeypatch, {"status": "confirmed", "start": {"dateTime": new.isoformat()}})
    assert await calsync.run(NOW) == 1
    assert env["move"].call_args.args == ("tg_1", new, "ev1", CALL) and env["alert"].call_args.args[1] == new
    env["clear"].assert_not_awaited()


@pytest.mark.asyncio
async def test_same_time_nothing(env, monkeypatch):
    _ev(monkeypatch, {"status": "confirmed", "start": {"dateTime": (CALL + timedelta(seconds=20)).isoformat()}})
    assert await calsync.run(NOW) == 0
    env["alert"].assert_not_awaited() and env["move"].assert_not_awaited()


@pytest.mark.asyncio
async def test_google_error_keeps_booking(env, monkeypatch):
    _ev(monkeypatch, exc=RuntimeError("google 500"))
    assert await calsync.run(NOW) == 0
    env["clear"].assert_not_awaited()


@pytest.mark.asyncio
async def test_every_10_minutes(env, monkeypatch):
    _ev(monkeypatch, None)
    await calsync.run(NOW)
    assert await calsync.run(NOW + timedelta(minutes=5)) == 0          # чаще 10 минут — не сверяем
    env["clear"].assert_not_awaited()
    await calsync.run(NOW + timedelta(minutes=11))
    env["clear"].assert_awaited()


@pytest.mark.asyncio
async def test_fuse_when_many_missing(env, monkeypatch):
    """Не нашлось 3 события разом — это доступ к календарю: ничего не снимаем, алерт разработке."""
    monkeypatch.setattr(db, "upcoming_booked_calls", AsyncMock(return_value=[
        {"phone": f"tg_{i}", "name": "X", "videocall_at": CALL, "videocall_event_id": f"ev{i}", "funnel_stage": "videocall_set"}
        for i in range(3)]))
    _ev(monkeypatch, None)
    for k in range(3):
        assert await calsync.run(NOW + timedelta(minutes=11 * k)) == 0
    env["clear"].assert_not_awaited() and env["err"].assert_awaited()


@pytest.mark.asyncio
async def test_changed_meanwhile_no_alert(env, monkeypatch):
    """Бот за это время сам поменял бронь — условный UPDATE ничего не тронул: без алерта."""
    env["clear"].return_value = False
    _ev(monkeypatch, None)
    await calsync.run(NOW)
    assert await calsync.run(NOW + timedelta(minutes=11)) == 0
    env["alert"].assert_not_awaited()


@pytest.mark.asyncio
async def test_not_stage_regress_if_not_call_stage(env, monkeypatch):
    monkeypatch.setattr(db, "upcoming_booked_calls", AsyncMock(return_value=[
        {"phone": "tg_1", "name": "J", "videocall_at": CALL, "videocall_event_id": "ev1", "funnel_stage": "client_agency"}]))
    _ev(monkeypatch, None)
    await calsync.run(NOW)
    await calsync.run(NOW + timedelta(minutes=11))
    env["stage"].assert_not_awaited()


@pytest.mark.asyncio
async def test_alert_text(monkeypatch):
    sent = []
    monkeypatch.setattr(escalation, "_send_business_alert", AsyncMock(side_effect=lambda t, *a, **k: sent.append(t)))
    await escalation.notify_calendar_change({"phone": "tg_1", "name": "Juan"}, None)
    await escalation.notify_calendar_change({"phone": "tg_1", "name": "Juan"},
                                            datetime(2026, 12, 3, 22, 30, tzinfo=timezone.utc))
    assert sent[0].startswith("🗓 Событие звонка не нашлось в календаре, в CRM звонок снят")
    assert "перенесли в календаре на 03.12 16:30 (Мехико)" in sent[1] and "предупреди его сама" in sent[1]
