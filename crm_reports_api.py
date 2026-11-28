"""CRM: отчёт за месяц (шаг 6 плана Риты, 2026-11-26).

GET /api/mini/reports?month=YYYY-MM — лиды (WhatsApp / Telegram), сколько дошли до цены и до созвона, созвоны и
их итоги, купили (и на сколько), почему не купили, дней от первого сообщения до покупки, по менеджерам и по месяцам.
Месяц — по Мехико.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query

import db
import escalation
from mini_auth import require_admin

logger = logging.getLogger("matchmatch.crm_reports_api")
router = APIRouter(prefix="/api/mini", tags=["crm-reports"])
CDMX = ZoneInfo("America/Mexico_City")


def month_bounds(month: Optional[str], now: Optional[datetime] = None) -> tuple[datetime, datetime, str]:
    """'2026-11' → (начало, начало следующего, '2026-11') по Мехико; пусто — текущий месяц."""
    now = now or datetime.now(CDMX)
    if month:
        try:
            y, m = (int(x) for x in month.split("-"))
            start = datetime(y, m, 1, tzinfo=CDMX)
        except (ValueError, TypeError):
            raise HTTPException(status_code=422, detail="month must be YYYY-MM")
    else:
        start = datetime(now.year, now.month, 1, tzinfo=CDMX)
    end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1, tzinfo=CDMX)
    return start, end, f"{start.year:04d}-{start.month:02d}"


def build_deals(raw: dict | None) -> dict:
    """Сделки за месяц по воронкам (план Риты): купили / не купили, доля выигранных = купили / (купили + не купили),
    сумма договоров и реально получено (по валютам), созвонов и дней до покупки, купившие из новых лидов месяца."""
    raw = raw or {}
    out: dict = {}
    for product in ("agency", "event"):
        per = next((r for r in raw.get("per") or [] if r["product"] == product), {})
        won, lost = int(per.get("won") or 0), int(per.get("lost") or 0)
        sp = next((r for r in raw.get("speed") or [] if r["product"] == product), {})
        money = lambda rows: [{"currency": r["currency"] or "", "amount": float(r["amount"] or 0)}
                              for r in rows if r["product"] == product]
        out[product] = {
            "won": won, "lost": lost, "open": int(per.get("open_now") or 0),
            "winRate": round(won * 100 / (won + lost), 1) if won + lost else None,
            "wonNewLeads": int(per.get("won_new_leads") or 0),
            "value": money(raw.get("value") or []), "received": money(raw.get("received") or []),
            "daysToClose": round(float(sp["days_to_close"]), 1) if sp.get("days_to_close") is not None else None,
            "callsToClose": round(float(sp["calls_to_close"]), 1) if sp.get("calls_to_close") is not None else None,
        }
    out["lostReasons"] = [{"reason": r["reason"], "count": int(r["n"])} for r in raw.get("reasons") or []]
    return out


def build_report(raw: dict, trend: list[dict], month: str) -> dict:
    """Чистая функция: сырые цифры → ответ отчёта."""
    reached = raw.get("reached") or {}
    calls = raw.get("calls") or {}
    leads = raw.get("leads") or {}
    total = int(leads.get("total") or 0)
    tg = int(leads.get("telegram") or 0)
    bought = int(raw["bought"]) if raw.get("bought") is not None else \
        int(reached.get("client_agency", 0)) + int(reached.get("event_attended", 0))
    days = raw.get("days_to_buy")
    held = sum(n for k, n in calls.items() if k in ("bought", "not_bought", "thinking"))
    return {
        "month": month,
        "leads": {"total": total, "whatsapp": total - tg, "telegram": tg},
        "funnel": [
            {"key": "leads", "label": "Новые лиды", "value": total},
            {"key": "qualified", "label": "Подходят", "value": int(reached.get("qualified", 0))},
            {"key": "pitched", "label": "Узнали цену", "value": int(reached.get("pitched", 0))},
            {"key": "call", "label": "Созвон назначен", "value": int(reached.get("videocall_set", 0))},
            {"key": "held", "label": "Созвон прошёл", "value": held},
            {"key": "bought", "label": "Купили", "value": bought},
        ],
        "calls": {k: int(calls.get(k, 0)) for k in ("bought", "not_bought", "thinking", "no_show", "rescheduled")},
        "notBought": int(reached.get("lost", 0)),
        "amount": float(raw.get("amount") or 0),
        "avgDaysToBuy": round(float(days), 1) if days is not None else None,
        "reasons": [{"reason": r["reason"], "count": int(r["n"])} for r in raw.get("reasons") or []],
        "byManager": [{"name": r["name"], "calls": int(r["calls"]), "bought": int(r["bought"])}
                      for r in raw.get("by_manager") or []],
        "trend": [{"month": r["month"], "leads": int(r["leads"]), "bought": int(r["bought"])} for r in trend],
        "deals": build_deals(raw["deals"]) if raw.get("deals") is not None else None,
        "confirmations": _confirmations(raw.get("confirmations")),
        "cohort": raw.get("cohort"),
    }


def _confirmations(c: dict | None) -> dict | None:
    """Утренние подтверждения: отправили, подтвердили, перенесли, отменили, ответили своими словами, не ответили."""
    if c is None:
        return None
    keys = {"sent": "enviado", "confirmed": "confirmado", "rescheduled": "cambio", "cancelled": "cancelado",
            "text": "texto", "noAnswer": "sin_respuesta"}
    return {k: int(c.get(v, 0)) for k, v in keys.items()}


@router.get("/reports")
async def reports(month: Optional[str] = Query(default=None), _: dict = Depends(require_admin)) -> dict:
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")
    start, end, label = month_bounds(month)
    since = datetime(start.year - (start.month <= 5), (start.month - 6) % 12 + 1, 1, tzinfo=CDMX)
    try:
        raw = await db.report_month(start, end)
        try:
            raw["deals"] = await db.report_deals(start, end)
        except Exception:
            # сделки — отдельный блок: их сбой не роняет весь отчёт (ревью 2026-11-27)
            logger.exception("report_deals failed — отчёт без сделок")
            raw["deals"] = None
        # подтверждения и «лиды месяца» — тоже отдельно: их сбой не роняет отчет
        try:
            raw["confirmations"] = await db.report_confirmations(start, end)
        except Exception:
            logger.exception("report confirmations failed")
            raw["confirmations"] = None
        try:
            raw["cohort"] = await db.report_cohort(start, end, sorted(await db.bypass_phone_set()))
        except Exception:
            logger.exception("report cohort failed")
            raw["cohort"] = None
        trend = await db.report_trend(since)
    except Exception as e:
        logger.exception("GET /reports failed")
        await escalation.notify_error("crm.reports", repr(e))
        raise HTTPException(status_code=500, detail="Failed to build report") from e
    return build_report(raw, trend, label)
