"""CRM: сделки (план Риты, 2026-11-27). Логика — deals.py, хранение — таблица deals (migrations/010).

GET    /api/mini/lead/{phone}/deals   — сделки лида
POST   /api/mini/lead/{phone}/deals   — новая сделка (подбор / ивент)
PATCH  /api/mini/deals/{id}           — этап, сумма, оплата, причина, кто ведёт, заметка
DELETE /api/mini/deals/{id}           — удалить ошибочную
GET    /api/mini/deals?product=       — доска одной воронки (открытые + закрытые за 90 дней)
GET    /api/mini/deals/export         — Excel
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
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


def deal_out(d: dict) -> dict:
    return {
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
    except Exception as e:
        await _alert_500("lead_deals", e)
    return {"deals": [deal_out(r) for r in rows]}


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
    return {"deal": deal_out(row)}


class DealPatch(BaseModel):
    status: Optional[str] = None
    amount: Optional[float] = None
    currency: Optional[str] = None
    paidAmount: Optional[float] = None
    paidAt: Optional[str] = None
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
    if "paidAmount" in raw:
        fields["paid_amount"] = _money(raw["paidAmount"], "paidAmount")
        if fields["paid_amount"] is not None and "paidAt" not in raw and not deal.get("paid_at"):
            fields["paid_at"] = datetime.now(timezone.utc)
        if fields["paid_amount"] is None and "paidAt" not in raw:
            fields["paid_at"] = None
    if "paidAt" in raw:
        fields["paid_at"] = _parse_when(raw["paidAt"], "paidAt")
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
    except Exception as e:
        await _alert_500("patch_deal", e)
    if not row:
        raise HTTPException(status_code=404, detail="Deal not found")
    return {"deal": deal_out(row)}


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
    except Exception as e:
        await _alert_500("deals_export", e)
    out = [[
        PRODUCT_RU.get(r["product"], r["product"]), r.get("lead_name") or r.get("lead_whatsapp_name") or "",
        phone_text(r.get("lead_phone")), STAGE_RU.get(r["status"], r["status"]),
        float(r["amount"]) if r.get("amount") is not None else None, r.get("currency") or "",
        float(r["paid_amount"]) if r.get("paid_amount") is not None else None, when(r.get("paid_at")),
        REASON_RU.get(r.get("lost_reason"), r.get("lost_reason") or ""), r.get("owner") or "",
        r["event_date"].isoformat() if isinstance(r.get("event_date"), date) else "",
        when(r.get("created_at")), when(r.get("closed_at")), r.get("notes") or "",
    ] for r in rows]
    head = ["Воронка", "Имя", "Телефон", "Этап", "Сумма", "Валюта", "Оплачено", "Дата оплаты", "Причина",
            "Кто ведёт", "Ивент", "Создана", "Закрыта", "Заметка"]
    return xlsx_response([("Сделки", head, out)], f"deals-{product or 'all'}-{today()}.xlsx")
