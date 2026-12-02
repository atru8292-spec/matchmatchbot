"""CRM: сделки (план Риты, 2026-11-27). Логика — deals.py, хранение — таблица deals (migrations/010).

GET    /api/mini/lead/{phone}/deals   — сделки лида
POST   /api/mini/lead/{phone}/deals   — новая сделка (подбор / ивент)
PATCH  /api/mini/deals/{id}           — этап, сумма, оплата, причина, кто ведёт, заметка
DELETE /api/mini/deals/{id}           — удалить ошибочную
POST   /api/mini/deals/{id}/payments  — пришли деньги: сумма и дата (частичные оплаты, 2026-11-28)
DELETE /api/mini/deals/{id}/payments/{pid} — удалить ошибочную оплату
GET    /api/mini/deals?product=       — доска одной воронки (открытые + закрытые за 90 дней)
GET    /api/mini/deals/export         — Excel
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import Response
from pydantic import BaseModel

import db
import deals
from crm_calls_api import _check_team_name, _parse_when
from crm_export_api import phone_text, today, when, xlsx_response
from mini_api import _alert_500, _iso, _norm_phone, _team_name
from mini_auth import require_admin

logger = logging.getLogger("matchmatch.crm_deals_api")
router = APIRouter(prefix="/api/mini", tags=["crm-deals"])

PRODUCT_RU = {"agency": "Агентство", "event": "Ивент"}   # не «подбор» (владелица 2026-11-27)
STAGE_RU = {"open": "Интересуется", "proposal": "Отправили условия", "contract": "Отправили договор", "won": "Купил",
            "lost": "Не купил", "deferred": "Отложил"}   # как в CRM (понятные названия, 2026-11-27)
REASON_RU = {"price": "дорого", "timing": "не сейчас", "competitor": "другое агентство",
             "not_interested": "не интересно", "no_response": "пропал", "not_qualified": "не подходит",
             "other": "другое"}


def _require_db() -> None:
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")


def _num(v) -> float | None:
    return float(v) if v is not None else None


def payment_out(p: dict) -> dict:
    return {"id": p["id"], "amount": _num(p.get("amount")), "paidAt": _iso(p.get("paid_at")),
            "source": p.get("source"), "createdBy": p.get("created_by"), "note": p.get("note")}


def deal_out(d: dict, payments: list[dict] | None = None) -> dict:
    return {
        "payments": [payment_out(p) for p in payments] if payments is not None else None,
        "id": str(d["id"]), "phone": d.get("lead_phone"), "product": d.get("product"), "status": d.get("status"),
        "amount": _num(d.get("amount")), "currency": d.get("currency"),
        "paidAmount": _num(d.get("paid_amount")), "paidAt": _iso(d.get("paid_at")),
        "lostReason": d.get("lost_reason"), "owner": d.get("owner"),
        "eventDate": d["event_date"].isoformat() if isinstance(d.get("event_date"), date) else d.get("event_date"),
        "closedAt": _iso(d.get("closed_at")), "stageChangedAt": _iso(d.get("stage_changed_at")),
        "notes": d.get("notes"), "createdAt": _iso(d.get("created_at")), "createdBy": d.get("created_by"),
        "lead": {"name": d.get("lead_name") or d.get("lead_whatsapp_name") or None, "age": d.get("lead_age"),
                 "profession": d.get("lead_profession"), "city": d.get("lead_city")},
    }


def _valid_id(deal_id: str) -> str:
    try:
        return str(uuid.UUID(deal_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Deal not found")


def _money(v, field: str):
    if v is None:
        return None
    m = deals.parse_money(v)
    if m is None or m > 100_000_000:
        raise HTTPException(status_code=422, detail=f"{field}: invalid")
    return m


def _currency(v: Optional[str]) -> Optional[str]:
    c = (v or "").strip().upper() or None
    if c is not None and (len(c) != 3 or not c.isalpha()):
        raise HTTPException(status_code=422, detail="currency: 3 letters (USD, MXN)")
    return c


def _paid_when(v: Optional[str], field: str) -> Optional[datetime]:
    """Когда пришли деньги. «2026-11-20» → полдень по Мехико (месяц в отчете не съедет). Позже завтра — 422."""
    if v is None or not str(v).strip():
        return None
    raw = str(v).strip()
    dt = _parse_when(raw + "T12:00:00" if len(raw) == 10 else raw, field)
    now = datetime.now(timezone.utc)
    if dt > now + timedelta(days=1):
        raise HTTPException(status_code=422, detail=f"{field}: in the future")
    if dt < now - timedelta(days=730):
        raise HTTPException(status_code=422, detail=f"{field}: older than 2 years")   # опечатка в годе
    return dt


async def _with_payments(row: dict) -> dict:
    return deal_out(row, (await db.list_deal_payments([str(row["id"])])).get(str(row["id"]), []))


def _event_date(v: Optional[str]) -> Optional[date]:
    if not v:
        return None
    try:
        return datetime.strptime(v.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="eventDate: YYYY-MM-DD")


@router.get("/lead/{phone}/deals")
async def lead_deals(phone: str, _: dict = Depends(require_admin)) -> dict:
    _require_db()
    p = _norm_phone(phone)
    try:
        lead = await db.get_lead_by_phone(p)
        rows = await db.list_lead_deals((lead or {}).get("phone") or p)
        pays = await db.list_deal_payments([str(r["id"]) for r in rows])
    except Exception as e:
        await _alert_500("lead_deals", e)
    return {"deals": [deal_out(r, pays.get(str(r["id"]), [])) for r in rows]}


class DealIn(BaseModel):
    product: str
    amount: Optional[float] = None
    currency: Optional[str] = None
    status: Optional[str] = None
    eventDate: Optional[str] = None
    owner: Optional[str] = None
    notes: Optional[str] = None


@router.post("/lead/{phone}/deals")
async def create_deal(phone: str, body: DealIn, user: dict = Depends(require_admin)) -> dict:
    _require_db()
    if body.product not in deals.PRODUCTS:
        raise HTTPException(status_code=422, detail="product: agency | event")
    status = body.status or "open"
    allowed = deals.EVENT_STAGES if body.product == "event" else deals.STAGES
    if status not in allowed:
        raise HTTPException(status_code=422, detail="status: unknown for this pipeline")
    fields = {"amount": _money(body.amount, "amount"),
              "currency": _currency(body.currency) or deals.DEFAULT_CURRENCY[body.product],
              "event_date": _event_date(body.eventDate), "owner": _check_team_name(body.owner, "owner"),
              "notes": (body.notes or "").strip()[:1000] or None, **deals.stage_fields(status)}
    p = _norm_phone(phone)
    try:
        lead = await db.get_lead_by_phone(p)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        row = await db.create_deal(lead["phone"], body.product, created_by=_team_name(user),
                                   **{k: v for k, v in fields.items() if v is not None or k == "closed_at"})
        await deals.log_stage(row, None, row["status"], _team_name(user), "crm")
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("create_deal", e)
    try:
        # старого клиента WhatsApp добавили в «Лиды» — он снова в работе, виден во «Все люди» (2026-12-02)
        await db.sacar_de_archivo(lead["phone"])
    except Exception:
        logger.exception("create_deal: не вернула из «Старых клиентов» %s", lead["phone"])
    return {"deal": deal_out(row)}


class DealPatch(BaseModel):
    status: Optional[str] = None
    amount: Optional[float] = None
    currency: Optional[str] = None
    paidAmount: Optional[float] = None     # «оплачено всего» (старое поле): разница — новой оплатой
    paidAt: Optional[str] = None           # дата для этой оплаты
    payment: Optional[float] = None        # пришло сейчас (новая оплата)
    lostReason: Optional[str] = None
    owner: Optional[str] = None
    notes: Optional[str] = None
    eventDate: Optional[str] = None


@router.patch("/deals/{deal_id}")
async def patch_deal(deal_id: str, body: DealPatch, user: dict = Depends(require_admin)) -> dict:
    """Передаются только изменённые поля (null — стереть). Смена этапа пишется в историю."""
    _require_db()
    did = _valid_id(deal_id)
    raw = body.model_dump(exclude_unset=True)
    try:
        deal = await db.get_deal(did)
    except Exception as e:
        await _alert_500("patch_deal.get", e)
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    fields: dict = {}
    if "status" in raw:
        allowed = deals.EVENT_STAGES if deal["product"] == "event" else deals.STAGES
        if raw["status"] not in allowed:
            raise HTTPException(status_code=422, detail="status: unknown for this pipeline")
        if raw["status"] != deal["status"]:
            fields.update(deals.stage_fields(raw["status"]))
            if raw["status"] != "lost":
                fields["lost_reason"] = None
    if "amount" in raw:
        fields["amount"] = _money(raw["amount"], "amount")
    if "currency" in raw:
        fields["currency"] = _currency(raw["currency"]) or deals.DEFAULT_CURRENCY[deal["product"]]
    # оплаты — строками в deal_payments (2026-11-28): «оплачено всего» больше прежнего — разница новой оплатой,
    # меньше или стереть — нельзя (ошибочную оплату удаляют в списке оплат)
    paid_total = payment = None
    pay_when = _paid_when(raw.get("paidAt"), "paidAt")
    if "paidAmount" in raw:
        paid_total = _money(raw["paidAmount"], "paidAmount")
        if paid_total is None:
            raise HTTPException(status_code=422, detail="paidAmount: delete a payment instead")
        if paid_total < (deal.get("paid_amount") or 0):
            raise HTTPException(status_code=422, detail="paidAmount: below payments, delete a payment instead")
    if raw.get("payment") is not None:
        payment = _money(raw["payment"], "payment")
        if not payment:
            raise HTTPException(status_code=422, detail="payment: must be > 0")
    if "paidAt" in raw and paid_total is None and payment is None:
        if deal.get("paid_amount"):
            raise HTTPException(status_code=422, detail="paidAt: change the date of a payment instead")
        fields["paid_at"] = pay_when          # оплачено без суммы (сумму впишут позже)
    if "lostReason" in raw:
        r = raw["lostReason"]
        if r is not None and r not in deals.LOST_REASONS:
            raise HTTPException(status_code=422, detail="lostReason: unknown")
        fields["lost_reason"] = r
    if "owner" in raw:
        fields["owner"] = _check_team_name(raw["owner"], "owner")
    if "notes" in raw:
        fields["notes"] = (raw["notes"] or "").strip()[:1000] or None
    if "eventDate" in raw:
        fields["event_date"] = _event_date(raw["eventDate"])
    try:
        row = await db.update_deal(did, **fields)
        if row and "status" in fields:
            await deals.log_stage(row, deal["status"], row["status"], _team_name(user), "crm")
        if row and paid_total is not None:
            row = await db.set_paid_total(did, paid_total, paid_at=pay_when, created_by=_team_name(user)) or row
        if row and payment is not None:
            row = await db.add_deal_payment(did, payment, paid_at=pay_when, created_by=_team_name(user)) or row
        if row:
            out = await _with_payments(row)
    except db.PaidDecrease:
        raise HTTPException(status_code=422, detail="paidAmount: below payments, delete a payment instead")
    except Exception as e:
        await _alert_500("patch_deal", e)
    if not row:
        raise HTTPException(status_code=404, detail="Deal not found")
    return {"deal": out}


class PaymentIn(BaseModel):
    amount: float
    paidAt: Optional[str] = None      # когда пришли; нет — сейчас
    note: Optional[str] = None


@router.post("/deals/{deal_id}/payments")
async def add_payment(deal_id: str, body: PaymentIn, user: dict = Depends(require_admin)) -> dict:
    """Пришли деньги (часть или всё): своя строка с датой — в отчет попадет в месяц, когда пришли."""
    _require_db()
    did = _valid_id(deal_id)
    amount = _money(body.amount, "amount")
    if not amount:
        raise HTTPException(status_code=422, detail="amount: must be > 0")
    when_ = _paid_when(body.paidAt, "paidAt")
    try:
        row = await db.add_deal_payment(did, amount, paid_at=when_, created_by=_team_name(user),
                                        note=(body.note or "").strip()[:300] or None)
        if row:
            await db.log_manager_action(row["lead_phone"], "deal_payment", _team_name(user) or "crm",
                                        meta={"deal_id": did, "amount": float(amount)})
            out = await _with_payments(row)
    except Exception as e:
        await _alert_500("add_payment", e)
    if not row:
        raise HTTPException(status_code=404, detail="Deal not found")
    return {"deal": out}


@router.delete("/deals/{deal_id}/payments/{payment_id}")
async def delete_payment(deal_id: str, payment_id: int = Path(..., ge=1, le=2**63 - 1),
                         user: dict = Depends(require_admin)) -> dict:
    _require_db()
    did = _valid_id(deal_id)
    try:
        row = await db.delete_deal_payment(did, payment_id)
        if row:
            await db.log_manager_action(row["lead_phone"], "deal_payment_deleted", _team_name(user) or "crm",
                                        meta={"deal_id": did, "payment_id": payment_id})
            out = await _with_payments(row)
    except Exception as e:
        await _alert_500("delete_payment", e)
    if not row:
        raise HTTPException(status_code=404, detail="Payment not found")
    return {"deal": out}


@router.delete("/deals/{deal_id}")
async def delete_deal(deal_id: str, user: dict = Depends(require_admin)) -> dict:
    _require_db()
    did = _valid_id(deal_id)
    try:
        deal = await db.get_deal(did)
        if not deal:
            raise HTTPException(status_code=404, detail="Deal not found")
        await db.delete_deal(did)
        await db.log_manager_action(deal["lead_phone"], "deal_deleted", _team_name(user) or "crm",
                                    meta={"deal_id": did, "product": deal["product"], "status": deal["status"]})
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("delete_deal", e)
    return {"ok": True}


@router.get("/deals")
async def board(product: str = Query("agency", pattern="^(agency|event)$"), _: dict = Depends(require_admin)) -> dict:
    _require_db()
    try:
        rows = await db.list_deals(product)
    except Exception as e:
        await _alert_500("deals_board", e)
    stages = deals.EVENT_STAGES if product == "event" else deals.STAGES
    out = [deal_out(r) for r in rows]
    # суммы — по валютам отдельно (доллары с песо не складываем)
    totals: dict = {s: {"count": 0, "amounts": {}} for s in stages}
    for d in out:
        t = totals.get(d["status"])
        if t is not None:
            t["count"] += 1
            if d["amount"]:
                cur = d["currency"] or ""
                t["amounts"][cur] = t["amounts"].get(cur, 0.0) + d["amount"]
    for t in totals.values():
        t["amounts"] = [{"currency": c, "amount": a} for c, a in t["amounts"].items()]
    return {"product": product, "stages": list(stages), "totals": totals, "deals": out}


@router.get("/deals/export")
async def export(product: Optional[str] = Query(None, pattern="^(agency|event)$"),
                 _: dict = Depends(require_admin)) -> Response:
    _require_db()
    try:
        rows = await db.list_deals_export(product)
        pays = await db.list_deal_payments([str(r["id"]) for r in rows])
    except Exception as e:
        await _alert_500("deals_export", e)

    def _pays(r) -> str:
        return "; ".join(f"{when(p['paid_at'])[:10]} {float(p['amount']):g}" for p in pays.get(str(r["id"]), []))
    out = [[
        PRODUCT_RU.get(r["product"], r["product"]), r.get("lead_name") or r.get("lead_whatsapp_name") or "",
        phone_text(r.get("lead_phone")), STAGE_RU.get(r["status"], r["status"]),
        float(r["amount"]) if r.get("amount") is not None else None, r.get("currency") or "",
        float(r["paid_amount"]) if r.get("paid_amount") is not None else None, when(r.get("paid_at")),
        REASON_RU.get(r.get("lost_reason"), r.get("lost_reason") or ""), r.get("owner") or "",
        r["event_date"].isoformat() if isinstance(r.get("event_date"), date) else "",
        when(r.get("created_at")), when(r.get("closed_at")), r.get("notes") or "", _pays(r),
    ] for r in rows]
    head = ["Воронка", "Имя", "Телефон", "Этап", "Сумма", "Валюта", "Оплачено", "Дата оплаты", "Причина",
            "Кто ведёт", "Ивент", "Создана", "Закрыта", "Заметка", "Оплаты"]
    return xlsx_response([("Сделки", head, out)], f"deals-{product or 'all'}-{today()}.xlsx")
