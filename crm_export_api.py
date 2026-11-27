"""CRM: «Скачать в Excel» (2026-11-27). Файл .xlsx — открывается в Excel/Google Таблицах без вопросов
про кодировку и разделитель (CSV с ';' в мексиканском Excel разъезжается в одну колонку).

GET /api/mini/leads/export.xlsx     — лиды под теми же фильтрами, что таблица (в mini_api: ?format=xlsx)
GET /api/mini/event/guests/export   — гости текущего ивента
GET /api/mini/calls/past/export     — прошедшие созвоны
GET /api/mini/whitelist/export      — клиенты агентства / личные контакты Ани (?kind=)
GET /api/mini/reports/export        — отчёт за месяц, по листу на раздел
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

import db
import event_guests
import funnel
from crm_reports_api import CDMX as _CDMX, build_report, month_bounds
from mini_api import _alert_500
from mini_auth import require_admin
from xlsx_writer import XLSX_MEDIA, build_xlsx

logger = logging.getLogger("matchmatch.crm_export_api")
router = APIRouter(prefix="/api/mini", tags=["crm-export"])
CDMX = ZoneInfo("America/Mexico_City")

GUEST_RU = {"invited": "Пригласили", "maybe": "Думает", "going": "Придёт", "paid": "Оплатил",
            "attended": "Пришёл", "declined": "Не идёт"}
OUTCOME_RU = {"bought": "Купил", "not_bought": "Не купил", "thinking": "Думает",
              "no_show": "Не пришёл", "rescheduled": "Перенёс"}
REASON_RU = {"personal_contact": "личный контакт"}


def xlsx_response(sheets, filename: str) -> Response:
    return Response(content=build_xlsx(sheets), media_type=XLSX_MEDIA,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def when(dt) -> str:
    """Время по Мехико «ГГГГ-ММ-ДД ЧЧ:ММ» (ISO-строку тоже понимает)."""
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            return dt
    if not isinstance(dt, datetime):
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(CDMX).strftime("%Y-%m-%d %H:%M")


def phone_text(key: str | None, contact: str | None = None) -> str:
    """Ключ лида → номер для людей. Лид из Telegram — номер, который он дал (если дал)."""
    if key and key.startswith("tg_"):
        return contact or ""
    digits = "".join(ch for ch in (key or "") if ch.isdigit())
    return ("+" + digits) if digits else ""


def today() -> str:
    return datetime.now(CDMX).strftime("%Y-%m-%d")


def _require_db() -> None:
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")


@router.get("/event/guests/export")
async def export_guests(_: dict = Depends(require_admin)) -> Response:
    _require_db()
    try:
        date = await event_guests.current_event_date()
        rows = await db.list_event_guests(date) if date else []
    except Exception as e:
        await _alert_500("export_guests", e)
    order = {s: i for i, s in enumerate(("paid", "going", "maybe", "invited", "attended", "declined"))}
    rows.sort(key=lambda r: order.get((r.get("guest") or {}).get("status"), 9))
    out = []
    for r in rows:
        g = r.get("guest") or {}
        out.append([
            r.get("name") or r.get("whatsapp_name") or "",
            phone_text(r.get("phone"), r.get("contact_phone")),
            ("@" + r["tg_username"]) if r.get("tg_username") else "",
            r.get("age"), r.get("profession") or "", r.get("city") or "",
            GUEST_RU.get(g.get("status"), g.get("status") or ""),
            g.get("by") or "", when(g.get("at")), g.get("note") or "",
        ])
    head = ["Имя", "Телефон", "Telegram", "Возраст", "Профессия", "Город", "Статус", "Отметил", "Когда", "Заметка"]
    return xlsx_response([(f"Гости {date}" if date else "Гости", head, out)], f"guests-{date or today()}.xlsx")


@router.get("/calls/past/export")
async def export_past_calls(_: dict = Depends(require_admin)) -> Response:
    _require_db()
    try:
        rows, _more = await db.list_past_calls(datetime.now(timezone.utc), limit=5000)
    except Exception as e:
        await _alert_500("export_past_calls", e)
    out = [[
        when(r.get("at")),
        r.get("name") or r.get("whatsapp_name") or "",
        phone_text(r.get("phone")),
        r.get("age"), r.get("profession") or "",
        r.get("videocall_assignee") or "",
        OUTCOME_RU.get(r.get("outcome"), r.get("outcome") or "не отмечен"),
        float(r["amount"]) if r.get("amount") is not None else None,
        r.get("outcome_reason") or "",
        round(r["duration_sec"] / 60) if r.get("duration_sec") else None,
        funnel.stage_label(r.get("funnel_stage")),
    ] for r in rows]
    head = ["Когда (Мехико)", "Имя", "Телефон", "Возраст", "Профессия", "Кто вёл", "Итог", "Сумма",
            "Причина", "Запись, мин", "Этап сейчас"]
    return xlsx_response([("Прошедшие созвоны", head, out)], f"calls-{today()}.xlsx")


@router.get("/whitelist/export")
async def export_clients(kind: Optional[str] = Query(default=None, pattern="^(clients|contacts)$"),
                         _: dict = Depends(require_admin)) -> Response:
    _require_db()
    try:
        rows = await db.list_whitelist_with_names(limit=20000, kind=kind)
    except Exception as e:
        await _alert_500("export_clients", e)
    out = [[r.get("name") or r.get("whatsapp_name") or "", phone_text(r.get("phone")),
            REASON_RU.get(r.get("reason"), r.get("reason") or ""), r.get("added_by") or "", when(r.get("added_at"))]
           for r in rows]
    title = {"clients": "Клиенты агентства", "contacts": "Личные контакты Ани"}.get(kind or "", "Клиенты")
    return xlsx_response([(title, ["Имя", "Телефон", "Пометка", "Добавил", "Когда"], out)],
                         f"{kind or 'clients'}-{today()}.xlsx")


@router.get("/reports/export")
async def export_report(month: Optional[str] = Query(default=None), _: dict = Depends(require_admin)) -> Response:
    _require_db()
    start, end, label = month_bounds(month)
    since = datetime(start.year - (start.month <= 5), (start.month - 6) % 12 + 1, 1, tzinfo=_CDMX)
    try:
        raw = await db.report_month(start, end)
        try:
            raw["deals"] = await db.report_deals(start, end)
        except Exception:
            logger.exception("export_report: сделки не посчитались")
            raw["deals"] = None
        rep = build_report(raw, await db.report_trend(since), label)
    except Exception as e:
        await _alert_500("export_report", e)
    total = rep["leads"]["total"] or 0
    bought = next((f["value"] for f in rep["funnel"] if f["key"] == "bought"), 0)
    summary = [
        ["Месяц", label],
        ["Продажи, $", rep["amount"]],
        ["Купили", bought],
        ["Из лидов в покупку, %", round(bought * 100 / total, 1) if total else 0],
        ["Дней до покупки (в среднем)", rep["avgDaysToBuy"]],
        ["Новых лидов", total],
        ["  из WhatsApp", rep["leads"]["whatsapp"]],
        ["  из Telegram", rep["leads"]["telegram"]],
        ["Не купили", rep["notBought"]],
    ]
    sheets = [
        ("Сводка", ["Показатель", "Значение"], summary),
        ("Воронка", ["Этап", "Лидов", "% от лидов"],
         [[f["label"], f["value"], round(f["value"] * 100 / total, 1) if total else 0] for f in rep["funnel"]]),
        ("Итоги созвонов", ["Итог", "Созвонов"], [[OUTCOME_RU[k], v] for k, v in rep["calls"].items()]),
        ("Почему не купили", ["Причина", "Сколько"], [[r["reason"], r["count"]] for r in rep["reasons"]]),
        ("По менеджерам", ["Кто", "Созвонов", "Купили"], [[m["name"], m["calls"], m["bought"]] for m in rep["byManager"]]),
        ("По месяцам", ["Месяц", "Лиды", "Купили"], [[t["month"], t["leads"], t["bought"]] for t in rep["trend"]]),
        ("Сделки", ["Воронка", "Купили", "Не купили", "Доля выигранных, %", "В работе сейчас", "Сумма договоров",
                    "Получено", "Созвонов до покупки", "Дней до покупки", "Купили из новых лидов месяца"],
         [[{"agency": "Агентство", "event": "Ивент"}[k], d["won"], d["lost"], d["winRate"], d["open"],
           ", ".join(f"{m['amount']:,.0f} {m['currency']}" for m in d["value"]),
           ", ".join(f"{m['amount']:,.0f} {m['currency']}" for m in d["received"]),
           d["callsToClose"], d["daysToClose"], d["wonNewLeads"]]
          for k, d in ((k, rep["deals"][k]) for k in ("agency", "event"))] if rep.get("deals") else []),
    ]
    return xlsx_response(sheets, f"report-{label}.xlsx")
