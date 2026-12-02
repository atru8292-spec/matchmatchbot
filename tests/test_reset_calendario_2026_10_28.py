"""Сброс тестового лида удаляет событие его брони из календаря (2026-10-28): мини-CRM и scripts/reset_test_lead.
Только тестовые номера (…8880, …8289, …1866), по id из брони; реальных лидов не трогаем. Календарь — заглушка."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import booking
import db
import escalation
import gcal
from config import settings
from main import app
from mini_auth import require_admin
from scripts import reset_test_lead as r
from tests.test_reset_test_lead import TEST, conn_mock

PRUEBAS = "79635708880,525525098289,79150981866"
ANNA = "anna.vorobeva.podcast@gmail.com"


@pytest.fixture(autouse=True)
def cal(monkeypatch):
    monkeypatch.setattr(settings, "silent_bypass_phones", PRUEBAS)
    cancel = AsyncMock()
    monkeypatch.setattr(gcal, "cancel_event", cancel)
    return cancel


def _lead(phone, event="ev1", calendar=ANNA):
    return {"phone": phone, "videocall_event_id": event,
            "extra_data": {"videocall_calendar": calendar} if calendar else {}}


# ───────────────────────── booking.borrar_evento_de_prueba ─────────────────────────

@pytest.mark.parametrize("phone", ["wa_79635708880", "wa_5215525098289", "wa_79150981866"])
@pytest.mark.asyncio
async def test_test_lead_with_event_deleted_in_its_calendar(cal, phone):
    assert await booking.borrar_evento_de_prueba(_lead(phone)) == "ev1"
    cal.assert_awaited_once_with("ev1", ANNA)


@pytest.mark.asyncio
async def test_old_booking_without_calendar(cal):
    assert await booking.borrar_evento_de_prueba(_lead("wa_79635708880", calendar=None)) == "ev1"
    cal.assert_awaited_once_with("ev1", None)          # gcal ищет в текущем, потом в прежнем


@pytest.mark.asyncio
async def test_test_lead_without_event(cal):
    assert await booking.borrar_evento_de_prueba(_lead("wa_79635708880", event=None)) is None
    assert await booking.borrar_evento_de_prueba(None) is None
    cal.assert_not_awaited()


@pytest.mark.asyncio
async def test_real_lead_calendar_untouched(cal):
    assert await booking.borrar_evento_de_prueba(_lead("wa_5215512345678")) is None
    cal.assert_not_awaited()


# ───────────────────────── мини-CRM ─────────────────────────

@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[require_admin] = lambda: {"id": 1, "first_name": "Арина"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "reset_lead_history", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_mini_crm_reset_deletes_event(client, cal, monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead("wa_79635708880")))
    res = client.post("/api/mini/test-numbers/wa_79635708880/reset")
    assert res.status_code == 200 and res.json()["hadHistory"] is True
    cal.assert_awaited_once_with("ev1", ANNA)
    db.reset_lead_history.assert_awaited_once()
    assert db.log_manager_action.call_args.args[3]["calendar_event_deleted"] == "ev1"


def test_mini_crm_reset_without_event(client, cal, monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead("wa_79635708880", event=None)))
    assert client.post("/api/mini/test-numbers/wa_79635708880/reset").status_code == 200
    cal.assert_not_awaited() and db.reset_lead_history.assert_awaited_once()


def test_mini_crm_reset_real_lead_calendar_untouched(client, cal, monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead("wa_5215512345678")))
    # настоящего лида не сбрасываем вовсе (2026-12-02): 403, ни календаря, ни удаления
    assert client.post("/api/mini/test-numbers/wa_5215512345678/reset").status_code == 403
    cal.assert_not_awaited()
    db.reset_lead_history.assert_not_awaited()


def test_mini_crm_reset_calendar_error_still_resets(client, cal, monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead("wa_79635708880")))
    cal.side_effect = RuntimeError("google caído")
    err = AsyncMock()
    monkeypatch.setattr(escalation, "notify_error", err)
    assert client.post("/api/mini/test-numbers/wa_79635708880/reset").status_code == 200
    db.reset_lead_history.assert_awaited_once() and err.assert_awaited_once()


# ───────────────────────── scripts/reset_test_lead ─────────────────────────

def _conn(lead):
    c, calls = conn_mock()
    c.fetchrow = AsyncMock(return_value=lead)
    return c


@pytest.mark.asyncio
async def test_script_deletes_event(cal, tmp_path):
    s = await r.reset(_conn(_lead("wa_79635708880")), "wa_79635708880", TEST, commit=True, dirs=[tmp_path])
    assert s["evento"] == "ev1" and s["updated"] == "UPDATE 1"
    cal.assert_awaited_once_with("ev1", ANNA)


@pytest.mark.asyncio
async def test_script_without_event_and_dry_run(cal, tmp_path):
    s = await r.reset(_conn(_lead("wa_79635708880", event=None)), "wa_79635708880", TEST, commit=True,
                      dirs=[tmp_path])
    assert s["evento"] is None
    await r.reset(_conn(_lead("wa_79635708880")), "wa_79635708880", TEST, commit=False, dirs=[tmp_path])
    cal.assert_not_awaited()


@pytest.mark.asyncio
async def test_script_bypass_number_not_in_three_keeps_calendar(cal, tmp_path):
    """Номер во вкладке «Тест» мини-CRM, но не из трёх тестовых — сброс в БД есть, календарь не трогаем."""
    phone = "wa_5215500008289"
    s = await r.reset(_conn(_lead(phone)), phone, TEST, commit=True, dirs=[tmp_path])
    assert s["evento"] is None and s["updated"] == "UPDATE 1"
    cal.assert_not_awaited()
