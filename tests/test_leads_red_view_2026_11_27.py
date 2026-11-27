"""Вид списка «ждут одобрения Instagram» (view=red) для «Сегодня» (ревью 2026-11-27): лид, приславший
соцсеть вместо фото, не теряется, даже если последнее сообщение не от него или ждет дольше 7 дней."""
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import db
from main import app
from mini_auth import require_admin


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[require_admin] = lambda: {"id": 1, "first_name": "Аня"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_where_red_has_no_waiting_window():
    where_sql, _ = db._leads_where(None, None, None, None, None, red=True)
    assert "red_pendiente" in where_sql and "photo_received IS NOT TRUE" in where_sql
    assert "do_not_contact" in where_sql
    assert "7 days" not in where_sql and "direction" not in where_sql


def test_where_default_has_no_red():
    where_sql, _ = db._leads_where(None, None, None, None, None)
    assert "red_pendiente" not in where_sql


def test_endpoint_passes_red(client, monkeypatch):
    page = AsyncMock(return_value={"leads": [], "total": 0, "waiting": 0})
    monkeypatch.setattr(db, "list_leads_page", page)
    r = client.get("/api/mini/leads", params={"view": "red", "limit": 50})
    assert r.status_code == 200
    kw = page.await_args.kwargs
    assert kw["red"] is True and kw["waiting"] is False


def test_endpoint_rejects_unknown_view(client):
    assert client.get("/api/mini/leads", params={"view": "nope"}).status_code == 422
