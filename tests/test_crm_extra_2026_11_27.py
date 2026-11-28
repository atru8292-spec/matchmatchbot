"""CRM 2026-11-27: новый лид руками, гости ивента (места не всегда 30), прошедшие созвоны, «Новые» за 30 дней."""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import actions
import crm_extra_api
import db
import event_guests
from mini_auth import require_admin

ANYA = {"id": 6757251513, "first_name": "Anna", "username": "anya", "via": "password"}
LEAD = {"phone": "wa_5215500000001", "name": "Juan", "funnel_stage": "pitched", "mode": "auto"}


@pytest.fixture
def client(monkeypatch):
    import main
    main.app.dependency_overrides[require_admin] = lambda: dict(ANYA)
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=dict(LEAD)))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


# ----- номер из формы -----

@pytest.mark.parametrize("raw,key", [
    ("55 1234 5678", "wa_5215512345678"),          # 10 цифр без кода — Мексика
    ("+52 55 1234 5678", "wa_5215512345678"),
    ("+52 1 55 1234 5678", "wa_5215512345678"),
    ("+7 963 537-88-80", "wa_79635378880"),
])
def test_manual_phone_key(raw, key):
    assert crm_extra_api.manual_phone_key(raw) == key


@pytest.mark.parametrize("raw", ["", "123", "abc", "1" * 16])
def test_manual_phone_key_rechaza(raw):
    with pytest.raises(HTTPException) as e:
        crm_extra_api.manual_phone_key(raw)
    assert e.value.status_code == 422


# ----- + Лид -----

def test_crear_lead(client, monkeypatch):
    monkeypatch.setattr(db, "find_lead_by_any_phone", AsyncMock(return_value=None))
    create = AsyncMock(return_value={"phone": "wa_5215512345678"})
    owner, note = AsyncMock(return_value=True), AsyncMock()
    monkeypatch.setattr(db, "create_manual_lead", create)
    monkeypatch.setattr(db, "set_lead_owner", owner)
    monkeypatch.setattr(db, "add_lead_note", note)
    r = client.post("/api/mini/lead", json={"phone": "55 1234 5678", "name": " Carlos ", "telegram": "@carlos_mx",
                                            "cameFrom": "instagram", "interest": "event", "note": "знакомый Ани"})
    assert r.status_code == 200, r.text
    assert r.json() == {"existed": False, "phone": "wa_5215512345678", "name": "Carlos"}
    kw = create.call_args.kwargs
    assert create.call_args.args[0] == "wa_5215512345678"
    assert kw["name"] == "Carlos" and kw["interest"] == "event" and kw["came_from"] == "instagram"
    assert kw["tg_username"] == "carlos_mx" and kw["added_by"] == "Аня"
    assert owner.call_args.args == ("wa_5215512345678", "Аня")
    assert note.call_args.args == ("wa_5215512345678", "знакомый Ани")


def test_crear_lead_duplicado_devuelve_existente(client, monkeypatch):
    monkeypatch.setattr(db, "find_lead_by_any_phone", AsyncMock(return_value={"phone": "tg_42", "name": "Pepe"}))
    create = AsyncMock()
    monkeypatch.setattr(db, "create_manual_lead", create)
    r = client.post("/api/mini/lead", json={"phone": "5512345678"})
    assert r.json() == {"existed": True, "phone": "tg_42", "name": "Pepe"}
    create.assert_not_awaited()


def test_crear_lead_valida(client, monkeypatch):
    monkeypatch.setattr(db, "find_lead_by_any_phone", AsyncMock(return_value=None))
    assert client.post("/api/mini/lead", json={"phone": "12"}).status_code == 422
    assert client.post("/api/mini/lead", json={"phone": "5512345678", "telegram": "не ник"}).status_code == 422


def test_crear_lead_valores_raros_se_ignoran(client, monkeypatch):
    monkeypatch.setattr(db, "find_lead_by_any_phone", AsyncMock(return_value=None))
    create = AsyncMock(return_value={"phone": "wa_5215512345678"})
    monkeypatch.setattr(db, "create_manual_lead", create)
    monkeypatch.setattr(db, "set_lead_owner", AsyncMock())
    assert client.post("/api/mini/lead", json={"phone": "5512345678", "cameFrom": "hack", "interest": "x"}).status_code == 200
    assert create.call_args.kwargs["came_from"] is None and create.call_args.kwargs["interest"] is None


# ----- гости ивента -----

def _settings(capacity=""):
    return AsyncMock(return_value={"event_active": "1", "event_date": "2026-12-09", "event_address": "Cancún",
                                   "event_price_member": "6,000", event_guests.CAPACITY_KEY: capacity})


def test_guests_cuenta_lugares(client, monkeypatch):
    monkeypatch.setattr(db, "get_settings", _settings("24"))
    rows = [{"phone": f"wa_{i}", "name": f"G{i}", "guest": {"status": st, "by": "Аня"}}
            for i, st in enumerate(["paid", "paid", "going", "attended", "maybe", "declined", "invited"])]
    lg = AsyncMock(return_value=rows)
    monkeypatch.setattr(db, "list_event_guests", lg)
    d = client.get("/api/mini/event/guests").json()
    assert lg.call_args.args == ("2026-12-09",)
    assert d["event"]["capacity"] == 24 and d["event"]["address"] == "Cancún"
    assert d["taken"] == 4                      # paid×2 + going + attended
    assert d["counts"]["maybe"] == 1 and d["counts"]["declined"] == 1
    assert d["guests"][0]["status"] == "paid"


def test_guests_sin_capacidad_y_sin_ivent(client, monkeypatch):
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"event_date": ""}))
    lg = AsyncMock()
    monkeypatch.setattr(db, "list_event_guests", lg)
    d = client.get("/api/mini/event/guests").json()
    assert d["event"]["capacity"] is None and d["guests"] == [] and d["taken"] == 0
    lg.assert_not_awaited()


@pytest.mark.parametrize("raw,n", [("30", 30), ("", None), ("0", None), ("abc", None), (" 12 ", 12)])
def test_parse_capacity(raw, n):
    assert event_guests.parse_capacity(raw) == n


def test_put_guest(client, monkeypatch):
    monkeypatch.setattr(db, "get_settings", _settings())
    sg = AsyncMock(return_value=True)
    monkeypatch.setattr(db, "set_event_guest", sg)
    r = client.put(f"/api/mini/lead/{LEAD['phone']}/event-guest", json={"status": "going", "note": "+1 друг"})
    assert r.status_code == 200, r.text
    phone, date, guest = sg.call_args.args
    assert (phone, date) == (LEAD["phone"], "2026-12-09")
    assert guest["status"] == "going" and guest["by"] == "Аня" and guest["note"] == "+1 друг"
    # убрать из списка
    client.put(f"/api/mini/lead/{LEAD['phone']}/event-guest", json={"status": None})
    assert sg.call_args.args == (LEAD["phone"], "2026-12-09", None)
    assert client.put(f"/api/mini/lead/{LEAD['phone']}/event-guest", json={"status": "vip"}).status_code == 422


def test_put_guest_sin_fecha_409(client, monkeypatch):
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"event_date": ""}))
    assert client.put(f"/api/mini/lead/{LEAD['phone']}/event-guest", json={"status": "going"}).status_code == 409


def test_capacity(client, monkeypatch):
    ss = AsyncMock()
    monkeypatch.setattr(db, "set_setting", ss)
    assert client.put("/api/mini/event/capacity", json={"capacity": 40}).json() == {"capacity": 40}
    assert ss.call_args.args == (event_guests.CAPACITY_KEY, "40")
    client.put("/api/mini/event/capacity", json={"capacity": None})
    assert ss.call_args.args == (event_guests.CAPACITY_KEY, "")
    assert client.put("/api/mini/event/capacity", json={"capacity": 0}).status_code == 422


@pytest.mark.asyncio
async def test_pago_ivent_marca_pagado(monkeypatch):
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock(return_value=True))
    monkeypatch.setattr(actions, "maybe_send_invitation", AsyncMock())
    monkeypatch.setattr(actions, "_add_to_guest_list", AsyncMock())
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"event_date": "2026-12-09"}))
    sg = AsyncMock(return_value=True)
    monkeypatch.setattr(db, "set_event_guest", sg)
    import deals
    rec = AsyncMock()
    monkeypatch.setattr(deals, "record_payment", rec)
    await actions.confirm_payment("wa_5215500000001", "event_attended", source="stripe")
    assert rec.call_args.kwargs["product"] == "event" and str(rec.call_args.kwargs["event_date"]) == "2026-12-09"
    phone, date, guest = sg.call_args.args
    assert (phone, date, guest["status"]) == ("wa_5215500000001", "2026-12-09", "paid")


@pytest.mark.asyncio
async def test_pago_ivent_fallo_lista_no_rompe(monkeypatch):
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock(return_value=True))
    monkeypatch.setattr(actions, "maybe_send_invitation", AsyncMock())
    monkeypatch.setattr(actions, "_add_to_guest_list", AsyncMock())
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"event_date": "2026-12-09"}))
    monkeypatch.setattr(db, "set_event_guest", AsyncMock(side_effect=RuntimeError("db")))
    import deals
    monkeypatch.setattr(deals, "record_payment", AsyncMock())
    alert = AsyncMock()
    import escalation
    monkeypatch.setattr(escalation, "notify_error", alert)
    await actions.confirm_payment("wa_5215500000001", "event_attended")
    assert alert.await_count == 1


# ----- прошедшие созвоны -----

def test_past_calls(client, monkeypatch):
    rows = [{"call_id": 7, "at": None, "recording_status": "done", "outcome": "thinking", "amount": None,
             "phone": "tg_1", "name": "Leo", "funnel_stage": "videocall_set", "videocall_assignee": "Рита"},
            {"call_id": None, "at": None, "phone": "wa_2", "whatsapp_name": "Max", "funnel_stage": None}]
    lp = AsyncMock(return_value=(rows, True))
    monkeypatch.setattr(db, "list_past_calls", lp)
    d = client.get("/api/mini/calls/past?offset=100").json()
    assert lp.call_args.kwargs == {"limit": 100, "offset": 100}
    assert d["hasMore"] is True
    assert d["calls"][0]["outcome"] == "thinking" and d["calls"][0]["assignee"] == "Рита" and d["calls"][0]["callId"] == 7
    assert d["calls"][1]["name"] == "Max" and d["calls"][1]["outcome"] is None


# ----- воронка: «Новые» только за 30 дней -----

def test_pipeline_nuevos_activos(client, monkeypatch):
    seen = []

    async def pl(stages, limit=50, active_days=None, without_open_deal=False):
        seen.append((stages[0], limit, active_days))
        if stages[0] == "new":
            return ([], 1316) if limit == 0 else ([dict(LEAD, funnel_stage="new")], 3)
        return [], 0
    monkeypatch.setattr(db, "pipeline_leads", pl)
    cols = client.get("/api/mini/pipeline").json()["columns"]
    new = cols[0]
    assert new["count"] == 3 and new["older"] == 1313
    assert ("new", 50, 30) in seen
    seen.clear()
    cols = client.get("/api/mini/pipeline?old=1").json()["columns"]   # с old=1 — без фильтра по дням
    assert ("new", 50, None) in seen and "older" not in cols[0]


# ----- после ревью -----

def test_fill_event_sin_hora():
    import scheduler
    t = "Hola! hoy es el día del evento, qué emoción! Te espero a las [hora]"
    assert scheduler._fill_event(t, {"event_time": ""}).endswith("Te espero")
    assert scheduler._fill_event(t, {"event_time": "20:30"}).endswith("Te espero a las 20:30")


def test_leads_clients_flag(client, monkeypatch):
    page = AsyncMock(return_value={"leads": [], "total": 0, "waiting": 0})
    monkeypatch.setattr(db, "list_leads_page", page)
    client.get("/api/mini/leads", params={"search": "carlos", "clients": 1})
    assert page.call_args.kwargs["include_clients"] is True
    client.get("/api/mini/leads")
    assert page.call_args.kwargs["include_clients"] is False


def test_search_por_numero_de_lead_tg():
    where, args = db._leads_where(None, None, None, None, "+52 1 55 1234 5678")
    assert "contact_phone" in where and "5512345678" in args


def test_since_no_usa_last_message_at_vacio():
    where, _ = db._leads_where(None, None, None, "2026-11-01", None)
    assert "GREATEST(l.last_inbound_at" in where


def test_csv_fecha_del_ultimo_mensaje():
    import mini_api
    from datetime import datetime, timezone
    csv_text = mini_api._leads_to_csv([{"phone": "wa_1", "name": "A", "last_message_at": None,
                                        "last_message_created_at": datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)}])
    assert "2026-11-02" in csv_text or "02.11.2026" in csv_text


def test_crear_lead_arina_sin_responsable(monkeypatch):
    """Арина заводит лида — ответственного не ставим: созвоны ведут Аня и Рита (2026-11-27)."""
    import main
    main.app.dependency_overrides[require_admin] = lambda: {"id": 1009982311, "first_name": "Арина", "username": "arina"}
    try:
        monkeypatch.setattr(db, "is_ready", lambda: True)
        monkeypatch.setattr(db, "find_lead_by_any_phone", AsyncMock(return_value=None))
        monkeypatch.setattr(db, "create_manual_lead", AsyncMock(return_value={"phone": "wa_5215512345678"}))
        monkeypatch.setattr(db, "log_manager_action", AsyncMock())
        owner = AsyncMock()
        monkeypatch.setattr(db, "set_lead_owner", owner)
        r = TestClient(main.app).post("/api/mini/lead", json={"phone": "5512345678"})
        assert r.status_code == 200
        owner.assert_not_awaited()
    finally:
        main.app.dependency_overrides.clear()
