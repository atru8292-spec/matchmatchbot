"""«Сегодня» в CRM: у созвона виден ответ лида на утреннее напоминание (план Риты п.7, 2026-11-27).
Статус только по ТЕКУЩЕЙ брони (время в call_confirm совпадает с videocall_at), как confirmacion.esperando."""
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import confirmacion
import db
from main import app
from mini_auth import require_admin

UTC = timezone.utc
AT = datetime(2026, 11, 27, 17, tzinfo=UTC)


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[require_admin] = lambda: {"id": 1, "first_name": "Аня"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    yield TestClient(app)
    app.dependency_overrides.clear()


def _lead(cc, at=AT):
    return {"extra_data": {"call_confirm": cc}, "videocall_at": at}


class TestEstadoCrm:
    def test_states_for_current_booking(self):
        for est in ("pendiente", "confirmado", "cambio", "cancelado"):
            assert confirmacion.estado_crm(_lead({"estado": est, "at": AT.isoformat()})) == est

    def test_old_booking_is_ignored(self):
        old = datetime(2026, 11, 26, 17, tzinfo=UTC).isoformat()
        assert confirmacion.estado_crm(_lead({"estado": "confirmado", "at": old})) is None

    def test_no_state_or_not_sent(self):
        assert confirmacion.estado_crm(_lead(None)) is None
        assert confirmacion.estado_crm(_lead({"estado": "no_enviado"})) is None
        assert confirmacion.estado_crm(_lead({"estado": "confirmado", "at": AT.isoformat()}, at=None)) is None

    def test_small_clock_drift_ok(self):
        assert confirmacion.estado_crm(_lead({"estado": "confirmado", "at": "2026-11-27T17:00:30+00:00"})) == "confirmado"


class TestCallsEndpoint:
    def _row(self, cc):
        return {"phone": "wa_1", "name": "Ana", "funnel_stage": "videocall_set", "videocall_at": AT,
                "videocall_assignee": "Рита", "photo_received": True, "call_confirm": cc}

    def _get(self, client, monkeypatch, cc):
        monkeypatch.setattr(db, "list_upcoming_calls", AsyncMock(return_value=[self._row(cc)]))
        monkeypatch.setattr(db, "list_calls_awaiting_outcome", AsyncMock(return_value=[]))
        return client.get("/api/mini/calls").json()["upcoming"][0]

    def test_confirm_from_dict(self, client, monkeypatch):
        assert self._get(client, monkeypatch, {"estado": "confirmado", "at": AT.isoformat()})["confirm"] == "confirmado"

    def test_confirm_from_json_string(self, client, monkeypatch):
        cc = json.dumps({"estado": "pendiente", "at": AT.isoformat()})
        assert self._get(client, monkeypatch, cc)["confirm"] == "pendiente"

    def test_no_confirm(self, client, monkeypatch):
        assert self._get(client, monkeypatch, None)["confirm"] is None
        assert self._get(client, monkeypatch, "not json")["confirm"] is None
