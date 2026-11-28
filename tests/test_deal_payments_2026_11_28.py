"""Частичные оплаты (владелица 2026-11-28): каждая оплата — своя строка deal_payments с датой; «Получено» в отчете —
по месяцу, когда пришли деньги; «оплачено всего» — сумма оплат."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import db
from mini_auth import require_admin
from tests.test_deals_2026_11_27 import DID, PHONE, _deal

UTC = timezone.utc


# ── база: оплата строкой, пересчет суммы, уменьшать нельзя ──

class _Ctx:
    def __init__(self, v):
        self.v = v

    async def __aenter__(self):
        return self.v

    async def __aexit__(self, *a):
        return False


class _Conn:
    def __init__(self, deal=True, cur=Decimal("0"), deleted=True):
        self.sql: list[tuple] = []
        self._deal, self._cur, self._deleted = deal, cur, deleted

    def transaction(self):
        return _Ctx(None)

    async def fetchrow(self, q, *a):
        self.sql.append((q, a))
        if q.startswith("SELECT id") and "FROM deals" in q:
            return {"id": DID, "lead_phone": PHONE} if self._deal else None
        if q.startswith("DELETE FROM deal_payments"):
            return {"id": a[0]} if self._deleted else None
        return None

    async def fetchval(self, q, *a):
        self.sql.append((q, a))
        return self._cur

    async def execute(self, q, *a):
        self.sql.append((q, a))


@pytest.fixture
def conn(monkeypatch):
    holder = {"c": _Conn()}

    class _Pool:
        def acquire(self):
            return _Ctx(holder["c"])
    monkeypatch.setattr(db, "_get_pool", lambda: _Pool())
    monkeypatch.setattr(db, "get_deal", AsyncMock(return_value=_deal(paid_amount=Decimal("3000"))))
    return holder


def _q(c, part):
    return [x for x in c.sql if part in x[0]]


@pytest.mark.asyncio
async def test_add_payment_inserts_and_syncs(conn):
    when = datetime(2026, 11, 20, 18, tzinfo=UTC)
    row = await db.add_deal_payment(DID, Decimal("3000"), paid_at=when, created_by="Аня")
    c = conn["c"]
    ins = _q(c, "INSERT INTO deal_payments")
    assert ins and ins[0][1][:4] == (DID, PHONE, Decimal("3000"), when)
    sync = _q(c, "UPDATE deals d SET paid_amount")
    assert sync and "sum(amount)" in sync[0][0] and "min(paid_at)" in sync[0][0]
    assert "FOR UPDATE" in c.sql[0][0]                       # две оплаты разом не теряются
    assert row["paid_amount"] == Decimal("3000")


@pytest.mark.asyncio
async def test_add_payment_no_deal(conn):
    conn["c"] = _Conn(deal=False)
    assert await db.add_deal_payment(DID, Decimal("1")) is None
    assert not _q(conn["c"], "INSERT")


@pytest.mark.asyncio
async def test_set_total_adds_only_difference(conn):
    conn["c"] = _Conn(cur=Decimal("4000"))
    await db.set_paid_total(DID, Decimal("10000"))
    ins = _q(conn["c"], "INSERT INTO deal_payments")
    assert ins[0][1][2] == Decimal("6000")


@pytest.mark.asyncio
async def test_set_total_same_is_noop(conn):
    conn["c"] = _Conn(cur=Decimal("6000"))
    await db.set_paid_total(DID, Decimal("6000"))
    assert not _q(conn["c"], "INSERT") and not _q(conn["c"], "UPDATE deals")


@pytest.mark.asyncio
async def test_set_total_below_payments_refused(conn):
    conn["c"] = _Conn(cur=Decimal("6000"))
    with pytest.raises(db.PaidDecrease):
        await db.set_paid_total(DID, Decimal("5000"))
    assert not _q(conn["c"], "INSERT")


@pytest.mark.asyncio
async def test_delete_payment_resyncs(conn):
    await db.delete_deal_payment(DID, 7)
    c = conn["c"]
    assert _q(c, "DELETE FROM deal_payments")[0][1] == (7, DID)
    assert _q(c, "UPDATE deals d SET paid_amount")


@pytest.mark.asyncio
async def test_delete_payment_other_deal_none(conn):
    conn["c"] = _Conn(deleted=False)
    assert await db.delete_deal_payment(DID, 7) is None
    assert not _q(conn["c"], "UPDATE deals")


@pytest.mark.asyncio
async def test_report_received_by_payment_date(monkeypatch):
    seen = []

    class _P:
        async def fetch(self, q, *a):
            seen.append(q)
            return []
    monkeypatch.setattr(db, "_get_pool", lambda: _P())
    await db.report_deals(datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC))
    rec = [q for q in seen if "deal_payments" in q]
    assert rec and "p.paid_at >= $1" in rec[0] and "sum(p.amount)" in rec[0]


# ── API ──

@pytest.fixture
def client(monkeypatch):
    import main
    main.app.dependency_overrides[require_admin] = lambda: {"id": 6757251513, "first_name": "Anna", "username": "anya"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    pays = [{"id": 1, "deal_id": DID, "amount": Decimal("3000"), "paid_at": datetime(2026, 11, 5, 18, tzinfo=UTC),
             "source": "crm", "created_by": "Аня", "note": None}]
    monkeypatch.setattr(db, "list_deal_payments", AsyncMock(return_value={DID: pays}))
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_post_payment_date_only_is_noon_mexico(client, monkeypatch):
    add = AsyncMock(return_value=_deal(status="won", paid_amount=Decimal("3000")))
    monkeypatch.setattr(db, "add_deal_payment", add)
    r = client.post(f"/api/mini/deals/{DID}/payments", json={"amount": 3000, "paidAt": "2026-11-05"})
    assert r.status_code == 200, r.text
    at = add.call_args.kwargs["paid_at"]
    assert at.utcoffset() == timedelta(hours=-6) and (at.day, at.hour) == (5, 12)
    assert add.call_args.args == (DID, Decimal("3000")) and add.call_args.kwargs["created_by"] == "Аня"
    body = r.json()["deal"]
    assert body["payments"][0]["amount"] == 3000.0 and body["payments"][0]["paidAt"].startswith("2026-11-05")


@pytest.mark.parametrize("payload", [{"amount": 0}, {"amount": -5}, {"amount": 10, "paidAt": "2099-01-01"},
                                     {"amount": 10, "paidAt": "вчера"}])
def test_post_payment_validation(client, monkeypatch, payload):
    add = AsyncMock()
    monkeypatch.setattr(db, "add_deal_payment", add)
    assert client.post(f"/api/mini/deals/{DID}/payments", json=payload).status_code == 422
    add.assert_not_awaited()


def test_post_payment_unknown_deal_404(client, monkeypatch):
    monkeypatch.setattr(db, "add_deal_payment", AsyncMock(return_value=None))
    assert client.post(f"/api/mini/deals/{DID}/payments", json={"amount": 5}).status_code == 404


def test_delete_payment(client, monkeypatch):
    dl = AsyncMock(return_value=_deal(status="won", paid_amount=None))
    monkeypatch.setattr(db, "delete_deal_payment", dl)
    r = client.delete(f"/api/mini/deals/{DID}/payments/1")
    assert r.status_code == 200 and dl.call_args.args == (DID, 1)
    monkeypatch.setattr(db, "delete_deal_payment", AsyncMock(return_value=None))
    assert client.delete(f"/api/mini/deals/{DID}/payments/9").status_code == 404


def test_patch_payment_field_adds_row(client, monkeypatch):
    """«Купил» в CRM: «пришло сейчас» — новая оплата (не «оплачено всего»)."""
    monkeypatch.setattr(db, "get_deal", AsyncMock(return_value=_deal(status="contract")))
    monkeypatch.setattr(db, "update_deal", AsyncMock(return_value=_deal(status="won")))
    add = AsyncMock(return_value=_deal(status="won", paid_amount=Decimal("2000")))
    monkeypatch.setattr(db, "add_deal_payment", add)
    r = client.patch(f"/api/mini/deals/{DID}", json={"status": "won", "payment": 2000})
    assert r.status_code == 200, r.text
    assert add.call_args.args == (DID, Decimal("2000"))


@pytest.mark.parametrize("payload", [{"paidAmount": 1000}, {"paidAmount": None}, {"payment": 0},
                                     {"paidAt": "2026-11-01"}])
def test_patch_refuses_lowering_or_bare_date(client, monkeypatch, payload):
    """Уже внесено 3000: «оплачено 1000», стереть, ноль, дата без суммы — нельзя (удаляют оплату в списке)."""
    monkeypatch.setattr(db, "get_deal", AsyncMock(return_value=_deal(status="won", paid_amount=Decimal("3000"))))
    up = AsyncMock()
    monkeypatch.setattr(db, "update_deal", up)
    assert client.patch(f"/api/mini/deals/{DID}", json=payload).status_code == 422
    up.assert_not_awaited()


def test_lead_deals_include_payments(client, monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": PHONE}))
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[_deal(status="won")]))
    r = client.get(f"/api/mini/lead/{PHONE}/deals")
    assert r.status_code == 200
    assert [p["id"] for p in r.json()["deals"][0]["payments"]] == [1]


def test_export_lists_payments(client, monkeypatch):
    import io
    import zipfile
    monkeypatch.setattr(db, "list_deals_export", AsyncMock(return_value=[_deal(status="won")]))
    r = client.get("/api/mini/deals/export")
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    xml = "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xml"))
    assert "Оплаты" in xml and "2026-11-05 3000" in xml


# ── после ревью ──

@pytest.mark.asyncio
async def test_event_payment_repeat_without_event_date_no_second_ticket(monkeypatch):
    """Дата ивента не задана: повтор кнопки за сутки — тот же билет, вторая оплата не пишется."""
    import deals
    paid = _deal(product="event", status="won", paid_at=datetime.now(UTC) - timedelta(minutes=3))
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[paid]))
    cr, add = AsyncMock(), AsyncMock()
    monkeypatch.setattr(db, "create_deal", cr)
    monkeypatch.setattr(db, "add_deal_payment", add)
    assert await deals.record_payment(PHONE, product="event", amount="6,000", event_date=None) == paid
    cr.assert_not_awaited(); add.assert_not_awaited()


def test_update_deal_refuses_paid_amount():
    assert "paid_amount" not in db.DEAL_COLUMNS


def test_post_payment_too_old_and_bad_id(client, monkeypatch):
    monkeypatch.setattr(db, "add_deal_payment", AsyncMock())
    assert client.post(f"/api/mini/deals/{DID}/payments", json={"amount": 10, "paidAt": "2020-01-01"}).status_code == 422
    monkeypatch.setattr(db, "delete_deal_payment", AsyncMock(return_value=None))
    assert client.delete(f"/api/mini/deals/{DID}/payments/{2**64}").status_code == 422
    assert client.delete(f"/api/mini/deals/{DID}/payments/0").status_code == 422
