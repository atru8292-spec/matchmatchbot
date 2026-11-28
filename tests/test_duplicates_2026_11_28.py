"""Дубли (документ Риты, 2026-11-28): найти ту же персону (номер, почта, имя и возраст) и объединить карточки."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import db
from mini_auth import require_admin

T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


class _Ctx:
    def __init__(self, v):
        self.v = v

    async def __aenter__(self):
        return self.v

    async def __aexit__(self, *a):
        return False


class _Conn:
    def __init__(self, rows):
        self.rows, self.sql = rows, []

    def transaction(self):
        return _Ctx(None)

    async def fetch(self, q, *a):
        self.sql.append((q, a))
        return [r for r in self.rows if r["phone"] in a[0]]

    async def execute(self, q, *a):
        self.sql.append((q, a))


@pytest.fixture
def conn(monkeypatch):
    main = {"phone": "tg_1", "name": "Juan", "age": None, "city": None, "email": None, "profession": "Abogado",
            "extra_data": {"contact_phone": "+52 55 1234 5678"}, "photo_received": False, "do_not_contact": False,
            "created_at": datetime(2026, 11, 27, tzinfo=timezone.utc), "last_inbound_at": None, "funnel_stage": "new"}
    other = {"phone": "wa_5215512345678", "name": "Juan Perez", "age": 41, "city": "CDMX", "email": "j@x.mx",
             "profession": "Lawyer", "extra_data": {"owner": "Аня"}, "photo_received": True, "do_not_contact": False,
             "created_at": T0, "last_inbound_at": T0, "whatsapp_name": "Juan", "funnel_stage": "qualified"}
    c = _Conn([main, other])

    class _Pool:
        def acquire(self):
            return _Ctx(c)
    monkeypatch.setattr(db, "_get_pool", lambda: _Pool())
    return c


@pytest.mark.asyncio
async def test_merge_moves_history_fills_empty_and_deletes_other(conn):
    res = await db.merge_leads("tg_1", "wa_5215512345678")
    assert res["main"] == "tg_1" and set(res["filled"]) == {"age", "city", "email", "funnel_stage"}   # profession была
    upd = [q for q, _ in conn.sql if q.startswith("UPDATE ") and "SET lead_phone" in q]
    assert {q.split()[1] for q in upd} >= {"messages", "deals", "deal_payments", "lead_calls", "lead_tasks", "lead_notes"}
    lead_upd = next((q, a) for q, a in conn.sql if q.startswith("UPDATE leads SET"))
    assert lead_upd[1][1] == {"owner": "Аня", "contact_phone": "+52 55 1234 5678",      # extra: основная главнее
                              "merged_aliases": ["wa_5215512345678"]}
    assert lead_upd[1][2] is True                                                       # фото было у второй
    assert any(q.startswith("DELETE FROM leads") and a == ("wa_5215512345678",) for q, a in conn.sql)
    assert any("'merged'" in q for q, _ in conn.sql)
    assert lead_upd[1][1]["merged_aliases"] == ["wa_5215512345678"]
    assert "funnel_stage" in res["filled"]                                              # qualified дальше, чем new
    assert any(q.startswith("DELETE FROM outbox_messages") for q, _ in conn.sql)          # очередь не переносим
    assert "memoria_resumen = NULL" in lead_upd[0]


@pytest.mark.asyncio
async def test_merge_missing_or_same(conn):
    assert await db.merge_leads("tg_1", "tg_1") is None
    assert await db.merge_leads("tg_1", "wa_nope") is None


@pytest.fixture
def client(monkeypatch):
    import main
    main.app.dependency_overrides[require_admin] = lambda: {"id": 6757251513, "first_name": "Anna"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "tg_1"}))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_api_duplicates_and_merge(client, monkeypatch):
    monkeypatch.setattr(db, "find_duplicates", AsyncMock(return_value=[{
        "phone": "wa_5215512345678", "name": "Juan Perez", "age": 41, "email": None, "funnel_stage": "qualified",
        "last_inbound_at": T0, "created_at": T0, "reasons": ["phone"]}]))
    d = client.get("/api/mini/lead/tg_1/duplicates").json()["duplicates"]
    assert d[0]["channel"] == "whatsapp" and d[0]["reasonText"] == "тот же номер" and d[0]["stageLabel"]
    mg = AsyncMock(return_value={"main": "tg_1", "merged": "wa_5215512345678", "filled": ["age"]})
    monkeypatch.setattr(db, "merge_leads", mg)
    assert client.post("/api/mini/lead/tg_1/merge", json={"other": "wa_5215599999999"}).status_code == 422   # не дубль
    mg.assert_not_awaited()
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    r = client.post("/api/mini/lead/tg_1/merge", json={"other": "wa_5215512345678"})
    assert r.status_code == 200 and mg.call_args.args == ("tg_1", "wa_5215512345678")
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(side_effect=lambda p: p.startswith("wa_")))
    assert client.post("/api/mini/lead/tg_1/merge", json={"other": "wa_5215512345678"}).status_code == 409


def test_api_keeps_telegram_card(client, monkeypatch):
    """Открыта WhatsApp-карточка, дубль — Telegram: остается Telegram (там работает бот)."""
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_5215512345678"}))
    monkeypatch.setattr(db, "find_duplicates", AsyncMock(return_value=[{"phone": "tg_1"}]))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    mg = AsyncMock(return_value={"main": "tg_1", "merged": "wa_5215512345678", "filled": []})
    monkeypatch.setattr(db, "merge_leads", mg)
    r = client.post("/api/mini/lead/wa_5215512345678/merge", json={"other": "tg_1"})
    assert r.status_code == 200 and mg.call_args.args == ("tg_1", "wa_5215512345678") and r.json()["main"] == "tg_1"


@pytest.mark.asyncio
async def test_find_duplicates_uses_contact_phone(monkeypatch):
    seen = {}

    class P:
        async def fetchrow(self, q, *a):
            return {"phone": "tg_1", "name": "Juan  Perez", "whatsapp_name": None, "age": 41, "email": "J@X.mx ",
                    "extra_data": {"contact_phone": "+52 1 55 1234 5678"}}

        async def fetch(self, q, *a):
            seen["a"] = a
            return [{"phone": "wa_5215512345678", "name": "Juan", "age": 41, "email": "j@x.mx", "funnel_stage": "new",
                     "last_inbound_at": None, "created_at": T0, "by_phone": True, "by_email": True, "by_name": False},
                    {"phone": "tg_2", "name": "Otro", "age": 30, "email": None, "funnel_stage": "new",
                     "last_inbound_at": None, "created_at": T0, "by_phone": False, "by_email": False, "by_name": False}]
    monkeypatch.setattr(db, "_get_pool", lambda: P())
    out = await db.find_duplicates("tg_1")
    assert seen["a"][1] == ["5512345678"] and seen["a"][2] == "j@x.mx" and seen["a"][3] == "juan perez"
    assert [d["phone"] for d in out] == ["wa_5215512345678"] and out[0]["reasons"] == ["phone", "email"]
