"""CRM: воронка, перенос этапа, правка анкеты (2026-11-26)."""
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import crm_leads_api
import db
from mini_auth import require_admin

LEAD = {"phone": "wa_5215500000001", "name": "Juan", "funnel_stage": "pitched", "mode": "auto"}


@pytest.fixture
def client(monkeypatch):
    import main
    main.app.dependency_overrides[require_admin] = lambda: {"id": 6757251513, "first_name": "Anna", "username": "anya"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=dict(LEAD)))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_pipeline_columnas(client, monkeypatch):
    calls = []

    async def pl(stages, limit=50, active_days=None, without_open_deal=False):
        calls.append((stages, without_open_deal))
        return ([{**LEAD, "funnel_stage": stages[0]}] if stages[0] == "pitched" else []), (3 if stages[0] == "pitched" else 0)
    monkeypatch.setattr(db, "pipeline_leads", pl)
    r = client.get("/api/mini/pipeline")
    assert r.status_code == 200
    cols = r.json()["columns"]
    # две воронки (2026-11-28): доска лидов до звонка, «Купили/Не купили» — в «Сделках»
    assert [c["key"] for c in cols] == ["new", "photo", "qualified", "pitched", "call", "rejected"]
    pitched = next(c for c in cols if c["key"] == "pitched")
    assert pitched["count"] == 3 and pitched["leads"][0]["phone"] == LEAD["phone"]
    assert all(w for _, w in calls)                      # с открытой сделкой — не на доске лидов
    assert (["rejected"], True) in calls


def test_stage_compro_guarda_trato(client, monkeypatch):
    """«Купили» в воронке → сделка «подбор» купил с суммой (таблица deals, план Риты 2026-11-27)."""
    import deals
    st = AsyncMock(return_value=True)
    rec = AsyncMock()
    monkeypatch.setattr(db, "set_funnel_stage", st)
    monkeypatch.setattr(deals, "record_result_safe", rec)
    r = client.put(f"/api/mini/lead/{LEAD['phone']}/stage", json={"stage": "client_agency", "amount": 10000})
    assert r.status_code == 200 and r.json()["label"]
    assert st.call_args.args[:2] == (LEAD["phone"], "client_agency")
    kw = rec.call_args.kwargs
    assert kw["result"] == "won" and kw["product"] == "agency" and kw["amount"] == 10000


def test_stage_no_compro_con_motivo(client, monkeypatch):
    import deals
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock(return_value=True))
    rec = AsyncMock()
    monkeypatch.setattr(deals, "record_result_safe", rec)
    assert client.put(f"/api/mini/lead/{LEAD['phone']}/stage", json={"stage": "lost", "reason": "дорого"}).status_code == 200
    kw = rec.call_args.kwargs
    assert kw["result"] == "lost" and kw["reason"] == "дорого" and kw["product"] is None   # воронку решит интерес лида


def test_stage_intermedio_sin_trato_y_validacion(client, monkeypatch):
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock(return_value=True))
    deal = AsyncMock()
    monkeypatch.setattr(db, "set_deal", deal)
    assert client.put(f"/api/mini/lead/{LEAD['phone']}/stage", json={"stage": "qualified"}).status_code == 200
    deal.assert_not_awaited()
    assert client.put(f"/api/mini/lead/{LEAD['phone']}/stage", json={"stage": "nope"}).status_code == 422


def test_fields(client, monkeypatch):
    upd = AsyncMock(return_value=dict(LEAD))
    monkeypatch.setattr(db, "update_lead_fields", upd)
    r = client.put(f"/api/mini/lead/{LEAD['phone']}/fields", json={"age": 41, "maritalStatus": "divorciado", "city": "  "})
    assert r.status_code == 200
    kw = upd.call_args.kwargs
    assert kw == {"age": 41, "marital_status": "divorciado", "is_single": True, "city": None}
    r = client.put(f"/api/mini/lead/{LEAD['phone']}/fields", json={"maritalStatus": "casado"})
    assert upd.call_args.kwargs["is_single"] is False
    assert client.put(f"/api/mini/lead/{LEAD['phone']}/fields", json={"age": 12}).status_code == 422
    assert client.put(f"/api/mini/lead/{LEAD['phone']}/fields", json={"interest": "x"}).status_code == 422
    assert client.put(f"/api/mini/lead/{LEAD['phone']}/fields", json={}).status_code == 422


def test_404(client, monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=None))
    assert client.put("/api/mini/lead/wa_1/fields", json={"age": 40}).status_code == 404


@pytest.mark.asyncio
async def test_alerta_con_enlace_a_crm(monkeypatch):
    import escalation
    sent = []

    async def fake(token, chat, text, markup=None):
        sent.append(text); return True
    monkeypatch.setattr(escalation, "_send_telegram", fake)
    monkeypatch.setattr(escalation, "alert_recipients", lambda p: ("1",))
    await escalation._send_business_alert("hola", phone="tg_123")
    assert sent[0].endswith("/app/?lead=tg_123") and "🗂 В CRM:" in sent[0]
    assert escalation.crm_link("wa_52155").endswith("/app/?lead=wa_52155")


def test_estado_civil_con_negacion_no_toca_is_single(client, monkeypatch):
    upd = AsyncMock(return_value=dict(LEAD))
    monkeypatch.setattr(db, "update_lead_fields", upd)
    for v in ("sin pareja", "no casado", "en pareja"):
        client.put(f"/api/mini/lead/{LEAD['phone']}/fields", json={"maritalStatus": v})
        assert "is_single" not in upd.call_args.kwargs, v
    client.put(f"/api/mini/lead/{LEAD['phone']}/fields", json={"maritalStatus": "Separado"})
    assert upd.call_args.kwargs["is_single"] is True
