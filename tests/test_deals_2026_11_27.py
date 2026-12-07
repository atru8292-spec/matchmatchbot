"""Сделки (план Риты, 2026-11-27): подбор и ивент отдельно, оплачено ≠ сумма договора, история этапов."""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import crm_reports_api
import db
import deals
from mini_auth import require_admin

UTC = timezone.utc
PHONE = "wa_5215500000001"
DID = str(uuid.uuid4())


def _deal(**kw):
    base = {"id": DID, "lead_phone": PHONE, "product": "agency", "status": "open", "amount": None, "currency": "USD",
            "paid_amount": None, "paid_at": None, "lost_reason": None, "owner": None, "event_date": None,
            "closed_at": None, "stage_changed_at": None, "notes": None, "created_by": "Аня",
            "created_at": datetime(2026, 11, 20, tzinfo=UTC), "updated_at": None, "lead_name": "Luis"}
    base.update(kw)
    return base


# ----- правила -----

@pytest.mark.parametrize("text,code", [
    ("дорого", "price"), ("Дорого для него", "price"), ("не сейчас, через полгода", "timing"),
    ("выбрал другое агентство", "competitor"), ("пропал", "no_response"), ("не подходит по возрасту", "not_qualified"),
    ("не интересно", "not_interested"), ("жена против", "other"), ("price", "price"), ("", None), (None, None),
])
def test_reason_code(text, code):
    assert deals.reason_code(text) == code


@pytest.mark.parametrize("raw,val", [("6,000", Decimal("6000")), ("6 000", Decimal("6000")), (10000, Decimal("10000")),
                                     ("$10,000.50", Decimal("10000.50")), ("", None), ("abc", None), (None, None)])
def test_parse_money(raw, val):
    assert deals.parse_money(raw) == val


def test_product_for():
    assert deals.product_for({"interest": "event"}) == "event"
    assert deals.product_for({"interest": "both"}) == "agency" and deals.product_for(None) == "agency"


def test_stage_fields():
    now = datetime(2026, 11, 27, tzinfo=UTC)
    assert deals.stage_fields("won", now) == {"status": "won", "stage_changed_at": now, "closed_at": now}
    assert deals.stage_fields("proposal", now)["closed_at"] is None     # вернули в работу — не закрыта


# ----- record_result: одна логика для итога созвона, воронки и оплаты -----

@pytest.fixture
def store(monkeypatch):
    st = {"created": [], "updated": [], "log": [], "paid": []}
    monkeypatch.setattr(db, "find_open_deal", AsyncMock(return_value=None))
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[]))

    async def create(phone, product, **kw):
        st["created"].append((phone, product, kw))
        return _deal(product=product, **{k: v for k, v in kw.items() if k in _deal()})
    async def update(did, **kw):
        st["updated"].append((did, kw))
        return _deal(**{k: v for k, v in kw.items() if k in _deal()})
    async def add_pay(did, amount, **kw):
        st["paid"].append(("add", did, amount))
        return _deal(paid_amount=amount, paid_at=kw.get("paid_at"))
    async def set_total(did, total, **kw):
        st["paid"].append(("set", did, total))
        return _deal(paid_amount=total, paid_at=kw.get("paid_at"))
    monkeypatch.setattr(db, "create_deal", create)
    monkeypatch.setattr(db, "update_deal", update)
    monkeypatch.setattr(db, "add_deal_payment", add_pay)
    monkeypatch.setattr(db, "set_paid_total", set_total)
    monkeypatch.setattr(db, "log_manager_action", AsyncMock(side_effect=lambda *a, **k: st["log"].append((a, k))))
    return st


@pytest.mark.asyncio
async def test_won_creates_deal_with_default_currency(store):
    d = await deals.record_result(PHONE, result="won", lead={"interest": "agency"}, amount=10000, by="Аня", source="call")
    phone, product, kw = store["created"][0]
    assert (phone, product) == (PHONE, "agency") and kw["status"] == "won" and kw["currency"] == "USD"
    assert kw["amount"] == Decimal("10000") and kw["closed_at"] is not None
    assert store["log"][0][0][1] == "deal_stage" and store["log"][0][1]["meta"]["to"] == "won"
    assert d["status"] == "won"


@pytest.mark.asyncio
async def test_won_updates_open_deal(store, monkeypatch):
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[_deal(status="contract")]))
    await deals.record_result(PHONE, result="won", amount="10,000", by="Рита")
    did, kw = store["updated"][0]
    assert did == DID and kw["status"] == "won" and kw["amount"] == Decimal("10000")
    assert not store["created"]
    assert store["log"][0][1]["meta"]["from"] == "contract"


@pytest.mark.asyncio
async def test_lost_with_reason_code_and_note(store, monkeypatch):
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[_deal()]))
    await deals.record_result(PHONE, result="lost", reason="жена против")
    kw = store["updated"][0][1]
    assert kw["status"] == "lost" and kw["lost_reason"] == "other" and kw["notes"] == "жена против"


@pytest.mark.asyncio
async def test_open_keeps_stage(store, monkeypatch):
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[_deal(status="proposal")]))
    upd = AsyncMock(return_value=_deal(status="proposal", owner="Рита"))   # база вернёт строку с прежним этапом
    monkeypatch.setattr(db, "update_deal", upd)
    await deals.record_result(PHONE, result="open", owner="Рита")
    kw = upd.call_args.kwargs
    assert "status" not in kw and kw["owner"] == "Рита"          # «думает» — этап не трогаем
    assert not store["log"]


@pytest.mark.asyncio
async def test_open_creates_when_none(store):
    await deals.record_result(PHONE, result="open", lead={"interest": "event"})
    phone, product, kw = store["created"][0]
    assert product == "event" and kw["status"] == "open" and kw["currency"] == "MXN" and kw["closed_at"] is None


@pytest.mark.asyncio
async def test_repeat_payment_same_deal(store, monkeypatch):
    """Повтор подтверждения оплаты за час — та же сделка, без второй покупки."""
    closed = _deal(product="event", status="won", closed_at=datetime.now(UTC) - timedelta(minutes=5))
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[closed]))
    await deals.record_result(PHONE, result="won", product="event", paid_amount="6,000")
    # «оплачено всего» — строкой оплаты (deal_payments, 2026-11-28), не правкой поля сделки
    assert not store["created"] and store["paid"] == [("set", DID, Decimal("6000"))]
    assert all("paid_amount" not in kw for _, kw in store["updated"])


@pytest.mark.asyncio
async def test_safe_never_raises(monkeypatch):
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(side_effect=RuntimeError("db")))
    alert = AsyncMock()
    import escalation
    monkeypatch.setattr(escalation, "notify_error", alert)
    assert await deals.record_result_safe(PHONE, result="won") is None
    assert alert.await_args.args[0] == "deals.record_result"


# ----- API -----

@pytest.fixture
def client(monkeypatch):
    import main
    main.app.dependency_overrides[require_admin] = lambda: {"id": 6757251513, "first_name": "Anna", "username": "anya"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": PHONE, "interest": "agency"}))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    monkeypatch.setattr(db, "list_deal_payments", AsyncMock(return_value={}))
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_api_create_validates_pipeline(client, monkeypatch):
    cr = AsyncMock(return_value=_deal(product="event", status="open", currency="MXN"))
    monkeypatch.setattr(db, "create_deal", cr)
    # у ивента нет договора; proposal у ивента с 2026-12-07 — «был звонок, ждет оплаты»
    assert client.post(f"/api/mini/lead/{PHONE}/deals", json={"product": "event", "status": "contract"}).status_code == 422
    assert client.post(f"/api/mini/lead/{PHONE}/deals", json={"product": "vip"}).status_code == 422
    assert client.post(f"/api/mini/lead/{PHONE}/deals", json={"product": "agency", "owner": "Арина"}).status_code == 422
    r = client.post(f"/api/mini/lead/{PHONE}/deals", json={"product": "event", "amount": 6000, "eventDate": "2026-12-09"})
    assert r.status_code == 200, r.text
    kw = cr.call_args.kwargs
    assert kw["currency"] == "MXN" and kw["status"] == "open" and str(kw["event_date"]) == "2026-12-09"
    assert kw["created_by"] == "Аня"


def test_api_patch_stage_and_payment(client, monkeypatch):
    monkeypatch.setattr(db, "get_deal", AsyncMock(return_value=_deal(status="contract")))
    up = AsyncMock(side_effect=lambda did, **kw: _deal(**{k: v for k, v in kw.items() if k in _deal()}))
    monkeypatch.setattr(db, "update_deal", up)
    log = AsyncMock()
    monkeypatch.setattr(db, "log_manager_action", log)
    st = AsyncMock(side_effect=lambda did, total, **kw: _deal(status="won", amount=Decimal("12000"), paid_amount=total))
    monkeypatch.setattr(db, "set_paid_total", st)
    r = client.patch(f"/api/mini/deals/{DID}", json={"status": "won", "amount": 12000, "paidAmount": 6000})
    assert r.status_code == 200, r.text
    kw = up.call_args.kwargs
    assert kw["status"] == "won" and kw["closed_at"] is not None and kw["lost_reason"] is None
    assert "paid_amount" not in kw                                  # оплата — строкой в deal_payments
    assert st.call_args.args == (DID, Decimal("6000")) and r.json()["deal"]["paidAmount"] == 6000.0
    assert log.call_args.kwargs["meta"]["from"] == "contract" and log.call_args.kwargs["meta"]["to"] == "won"
    assert r.json()["deal"]["amount"] == 12000.0


def test_api_patch_validation(client, monkeypatch):
    monkeypatch.setattr(db, "get_deal", AsyncMock(return_value=_deal(product="event")))
    up = AsyncMock()
    monkeypatch.setattr(db, "update_deal", up)
    assert client.patch(f"/api/mini/deals/{DID}", json={"status": "contract"}).status_code == 422   # у билета нет договора
    assert client.patch(f"/api/mini/deals/{DID}", json={"lostReason": "aliens"}).status_code == 422
    assert client.patch("/api/mini/deals/not-a-uuid", json={"status": "won"}).status_code == 404
    up.assert_not_awaited()


def test_api_board_totals(client, monkeypatch):
    monkeypatch.setattr(db, "list_deals", AsyncMock(return_value=[
        _deal(status="open", amount=Decimal("10000")), _deal(id=str(uuid.uuid4()), status="open", amount=Decimal("15000")),
        _deal(id=str(uuid.uuid4()), status="won", amount=None)]))
    d = client.get("/api/mini/deals", params={"product": "agency"}).json()
    assert d["stages"] == list(deals.STAGES)
    assert d["totals"]["open"] == {"count": 2, "amounts": [{"currency": "USD", "amount": 25000.0}]}
    assert d["totals"]["won"] == {"count": 1, "amounts": []}
    assert client.get("/api/mini/deals", params={"product": "x"}).status_code == 422


def test_api_delete(client, monkeypatch):
    monkeypatch.setattr(db, "get_deal", AsyncMock(return_value=_deal()))
    dl = AsyncMock(return_value=True)
    monkeypatch.setattr(db, "delete_deal", dl)
    assert client.delete(f"/api/mini/deals/{DID}").json() == {"ok": True}
    assert dl.await_args.args == (DID,)


def test_api_export(client, monkeypatch):
    monkeypatch.setattr(db, "list_deals_export", AsyncMock(return_value=[
        _deal(status="lost", lost_reason="price", amount=Decimal("10000"))]))
    r = client.get("/api/mini/deals/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")


# ----- отчёт -----

def test_build_deals_metrics():
    out = crm_reports_api.build_deals({
        "per": [{"product": "agency", "won": 3, "lost": 1, "open_now": 5, "won_new_leads": 1},
                {"product": "event", "won": 4, "lost": 0, "open_now": 0, "won_new_leads": 4}],
        "value": [{"product": "agency", "currency": "USD", "amount": Decimal("30000")}],
        "received": [{"product": "agency", "currency": "USD", "amount": Decimal("12000")},
                     {"product": "event", "currency": "MXN", "amount": Decimal("24000")}],
        "speed": [{"product": "agency", "days_to_close": 14.25, "calls_to_close": 1.666}],
        "reasons": [{"reason": "price", "n": 1}]})
    a, e = out["agency"], out["event"]
    assert a["winRate"] == 75.0 and a["open"] == 5 and a["callsToClose"] == 1.7 and a["daysToClose"] == 14.2
    assert a["received"] == [{"currency": "USD", "amount": 12000.0}]   # деньги — что реально пришло
    assert e["winRate"] == 100.0 and e["received"] == [{"currency": "MXN", "amount": 24000.0}]
    assert out["lostReasons"] == [{"reason": "price", "count": 1}]
    empty = crm_reports_api.build_deals(None)
    assert empty["agency"]["winRate"] is None and empty["event"]["won"] == 0



# ----- оплата: идемпотентно, билет на каждый ивент отдельно -----

@pytest.mark.asyncio
async def test_payment_event_new_and_repeat(store, monkeypatch):
    from datetime import date
    ev = date(2026, 12, 9)
    await deals.record_payment(PHONE, product="event", amount="6,000", event_date=ev, by="оплата (manual)")
    phone, product, kw = store["created"][0]
    assert product == "event" and kw["status"] == "won" and kw["event_date"] == ev and "paid_amount" not in kw
    assert store["paid"] == [("add", DID, Decimal("6000"))]
    # повтор подтверждения — та же сделка уже оплачена → ничего нового
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[
        _deal(product="event", status="won", event_date=ev, paid_at=datetime.now(UTC))]))
    store["created"].clear()
    await deals.record_payment(PHONE, product="event", amount="6,000", event_date=ev)
    assert not store["created"] and not store["updated"]
    # билет на следующий ивент — новая сделка
    await deals.record_payment(PHONE, product="event", amount="6,000", event_date=date(2027, 1, 13))
    assert store["created"][0][2]["event_date"] == date(2027, 1, 13)


@pytest.mark.asyncio
async def test_payment_after_won_outcome_marks_same_deal(store, monkeypatch):
    """Итог «купил» уже завёл сделку без оплаты → подтверждение оплаты отмечает её, вторую не заводит."""
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[_deal(status="won", amount=Decimal("10000"))]))
    await deals.record_payment(PHONE, product="agency")
    did, kw = store["updated"][0]
    assert did == DID and kw["paid_at"] is not None and "status" not in kw
    assert not store["created"]


@pytest.mark.asyncio
async def test_payment_agency_open_and_repeat(store, monkeypatch):
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[_deal(status="contract")]))
    await deals.record_payment(PHONE, product="agency")
    assert store["updated"][0][1]["status"] == "won"
    store["updated"].clear()
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[_deal(status="won", paid_at=datetime.now(UTC))]))
    assert await deals.record_payment(PHONE, product="agency") is None     # уже оплачено — повтор
    assert not store["created"] and not store["updated"]


@pytest.mark.asyncio
async def test_confirm_payment_survives_deal_failure(monkeypatch):
    import actions, escalation
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock(return_value=True))
    monkeypatch.setattr(actions, "maybe_send_invitation", AsyncMock())
    monkeypatch.setattr(actions, "_add_to_guest_list", AsyncMock())
    monkeypatch.setattr(db, "get_settings", AsyncMock(side_effect=RuntimeError("db")))
    import event_guests
    monkeypatch.setattr(event_guests, "paid_automatically", AsyncMock())
    alert = AsyncMock()
    monkeypatch.setattr(escalation, "notify_error", alert)
    await actions.confirm_payment(PHONE, "event_attended")          # не падает
    assert alert.await_args.args[0] == "actions.deal_paid"



# ----- после ревью: без двойного учёта и без затирания -----

@pytest.mark.asyncio
async def test_correction_won_to_lost_same_deal(store, monkeypatch):
    """Итог «купил» исправили на «не купил» — та же сделка, не вторая."""
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[
        _deal(status="won", closed_at=datetime.now(UTC) - timedelta(days=1))]))
    await deals.record_result(PHONE, result="lost", reason="дорого")
    assert not store["created"]
    assert store["updated"][0][1]["status"] == "lost" and store["updated"][0][1]["lost_reason"] == "price"


@pytest.mark.asyncio
async def test_double_lost_no_new_deal(store, monkeypatch):
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[
        _deal(status="lost", lost_reason="price", closed_at=datetime.now(UTC) - timedelta(hours=2))]))
    await deals.record_result(PHONE, result="lost", reason="дорого")
    assert not store["created"]
    assert "status" not in store["updated"][0][1] and "closed_at" not in store["updated"][0][1]   # дату не двигаем


@pytest.mark.asyncio
async def test_payment_first_then_won_outcome_same_deal(store, monkeypatch):
    """Оплата пришла раньше итога «купил» (5 дней назад) — итог обновляет ту же сделку."""
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[
        _deal(status="won", paid_at=datetime.now(UTC) - timedelta(days=5), closed_at=datetime.now(UTC) - timedelta(days=5))]))
    await deals.record_result(PHONE, result="won", amount=10000)
    assert not store["created"] and store["updated"][0][1] == {"amount": Decimal("10000")}


@pytest.mark.asyncio
async def test_old_closed_deal_means_new_purchase(store, monkeypatch):
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[
        _deal(status="won", closed_at=datetime.now(UTC) - timedelta(days=200))]))
    await deals.record_result(PHONE, result="won", amount=12000)
    assert store["created"] and not store["updated"]                       # повторная покупка через полгода


@pytest.mark.asyncio
async def test_notes_appended_owner_kept(store, monkeypatch):
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[_deal(notes="звонить после 18", owner="Аня")]))
    await deals.record_result(PHONE, result="lost", reason="жена против", owner="Рита")
    kw = store["updated"][0][1]
    assert kw["notes"] == "звонить после 18\nжена против" and "owner" not in kw


@pytest.mark.asyncio
async def test_concurrent_results_one_deal(monkeypatch):
    """Два одновременных итога по одному человеку — одна сделка (блокировка на человека)."""
    import asyncio
    created: list = []

    async def list_deals(phone):
        await asyncio.sleep(0.01)
        return list(created)
    async def create(phone, product, **kw):
        await asyncio.sleep(0.01)
        d = _deal(product=product, status=kw.get("status", "open"), closed_at=kw.get("closed_at"))
        created.append(d)
        return d
    monkeypatch.setattr(db, "list_lead_deals", list_deals)
    monkeypatch.setattr(db, "create_deal", create)
    monkeypatch.setattr(db, "update_deal", AsyncMock(side_effect=lambda did, **kw: created[0]))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    await asyncio.gather(deals.record_result(PHONE, result="won"), deals.record_result(PHONE, result="won"))
    assert len(created) == 1


def test_api_create_brings_old_client_back(client, monkeypatch):
    # старого клиента WhatsApp добавили в «Лиды» — он снова во «Все люди» (2026-12-02)
    monkeypatch.setattr(db, "create_deal", AsyncMock(return_value=_deal(status="open")))
    back = AsyncMock(return_value=True)
    monkeypatch.setattr(db, "sacar_de_archivo", back)
    assert client.post(f"/api/mini/lead/{PHONE}/deals", json={"product": "agency"}).status_code == 200
    back.assert_awaited_once_with(PHONE)
    back.side_effect = RuntimeError("db")                 # сбой возврата не ломает добавление
    assert client.post(f"/api/mini/lead/{PHONE}/deals", json={"product": "agency"}).status_code == 200
