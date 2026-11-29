"""Фильтры списка лидов (документ Риты, 2026-11-28): источник, город, возраст, звонок скоро, просроченная задача."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import db
from mini_auth import require_admin


def test_where_builds_params():
    sql, args = db._leads_where(None, None, None, None, None, extra={
        "source": "instagram", "city": "Puebla ", "age_min": 30, "age_max": 50, "call_soon": True, "task_overdue": True})
    assert "l.source_campaign = $1" in sql and args[0] == "instagram"
    assert "lower(trim(l.city)) = lower($2)" in sql and args[1] == "Puebla"
    assert "l.age >= $3" in sql and "l.age <= $4" in sql and args[2:4] == [30, 50]
    assert "interval '24 hours'" in sql and "lead_tasks t" in sql and "t.due_at < now()" in sql


def test_where_no_source_and_empty():
    sql, args = db._leads_where(None, None, None, None, None, extra={"source": "none"})
    assert "COALESCE(l.source_campaign, '') = ''" in sql and args == []
    assert db._leads_where(None, None, None, None, None, extra={}) == (f"WHERE {db.sql_trabajo()}", [])


@pytest.fixture
def client(monkeypatch):
    import main
    main.app.dependency_overrides[require_admin] = lambda: {"id": 1009982311, "first_name": "Arina"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_api_passes_filters(client, monkeypatch):
    page = AsyncMock(return_value={"leads": [], "total": 0, "waiting": 0})
    monkeypatch.setattr(db, "list_leads_page", page)
    r = client.get("/api/mini/leads", params={"source": "Ref", "city": "CDMX", "ageMin": 30, "ageMax": 45,
                                              "callSoon": 1, "taskOverdue": 1})
    assert r.status_code == 200
    ex = page.call_args.kwargs["extra"]
    assert ex == {"source": "ref", "city": "CDMX", "age_min": 30, "age_max": 45, "call_soon": True, "task_overdue": True}
    assert client.get("/api/mini/leads", params={"ageMin": 5}).status_code == 422


def test_filter_options(client, monkeypatch):
    monkeypatch.setattr(db, "lead_cities", AsyncMock(return_value=["CDMX", "Puebla"]))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={}))
    d = client.get("/api/mini/leads/filters").json()
    assert d["cities"] == ["CDMX", "Puebla"] and d["sources"][0] == {"code": "instagram", "label": "Instagram Ани"}


def test_export_uses_same_filters_and_age_swap(client, monkeypatch):
    exp = AsyncMock(return_value=[])
    monkeypatch.setattr(db, "list_leads_for_export", exp)
    r = client.get("/api/mini/leads/export", params={"format": "xlsx", "city": "Puebla", "ageMin": 50, "ageMax": 30})
    assert r.status_code == 200
    ex = exp.call_args.kwargs["extra"]
    assert ex["city"] == "Puebla" and (ex["age_min"], ex["age_max"]) == (30, 50)


def test_none_code_reserved():
    import lead_links
    assert lead_links.norm_code("none") is None
    assert lead_links.code_from_label("None", set()) == "none_2"
