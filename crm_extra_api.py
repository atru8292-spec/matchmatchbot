"""CRM (2026-11-27): новый лид руками, гости ивента, прошедшие созвоны.

POST /api/mini/lead                    — завести лида (телефон обязателен; дубль → вернуть существующего)
GET  /api/mini/event/guests            — ивент + кто идёт (статусы, места)
PUT  /api/mini/lead/{phone}/event-guest — статус гостя текущего ивента (null — убрать из списка)
PUT  /api/mini/event/capacity          — сколько мест (мест не всегда 30; пусто — не считаем)
GET  /api/mini/calls/past              — прошедшие созвоны: запись, итог, кто вёл
POST /api/mini/lead/{phone}/red-social/{ok|foto} — соцсеть вместо фото: «Подходит» / «Попросить фото» (как в Telegram)
POST /api/mini/lead/{phone}/photo-review/{ok|otra|no} — пограничное фото: «Подходит» / «Попросить другое» / «Не подходит»
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

import actions
import db
import event_guests
import funnel
from mini_api import _actor, _alert_500, _iso, _norm_phone, _team_name
from mini_auth import require_admin
from phones import canonical_phone

logger = logging.getLogger("matchmatch.crm_extra_api")
router = APIRouter(prefix="/api/mini", tags=["crm-extra"])

CAME_FROM = ("instagram", "referral", "event", "telegram", "whatsapp", "other")
INTERESTS = ("agency", "event", "both")
_TG_USER_RE = re.compile(r"^@?([A-Za-z0-9_]{4,32})$")


def _require_db() -> None:
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")


def manual_phone_key(raw: str) -> str:
    """Номер из формы → ключ лида. 10 цифр без кода страны (первая 2-9) — Мексика: +52.
    Меньше 8 цифр — не номер (422)."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 10 and digits[0] in "23456789":
        digits = "52" + digits
    if not (8 <= len(digits) <= 15):
        raise HTTPException(status_code=422, detail="Проверь номер телефона")
    return canonical_phone(digits)


class NewLeadIn(BaseModel):
    phone: str
    name: Optional[str] = None
    telegram: Optional[str] = None
    cameFrom: Optional[str] = None
    interest: Optional[str] = None
    note: Optional[str] = None


@router.post("/lead")
async def create_lead(body: NewLeadIn, user: dict = Depends(require_admin)) -> dict:
    """Лид, которого команда заводит сама. Ведёт тот, кто завёл; бот сам ему не пишет (ручной режим).
    Такой номер уже есть (в любой форме или у лида из Telegram) → {existed: true, phone}, без дубля."""
    _require_db()
    key = manual_phone_key(body.phone)
    name = (body.name or "").strip()[:120] or None
    came_from = body.cameFrom if body.cameFrom in CAME_FROM else None
    interest = body.interest if body.interest in INTERESTS else None
    tg = None
    if (body.telegram or "").strip():
        m = _TG_USER_RE.match(body.telegram.strip())
        if not m:
            raise HTTPException(status_code=422, detail="Telegram: ник латиницей, например @carlos_mx")
        tg = m.group(1)
    who = _team_name(user)
    try:
        existing = await db.find_lead_by_any_phone(key)
        if existing:
            # был в «Старых клиентах» — завели снова, значит снова в работе: вернуть в рабочие списки (2026-11-29)
            ex = existing.get("extra_data") or {}
            if isinstance(ex, str):
                try:
                    ex = json.loads(ex)
                except ValueError:
                    ex = {}
            if isinstance(ex, dict) and ex.get("crm_oculto") == db.CRM_OCULTO_ARCHIVO:
                try:
                    await db.sacar_de_archivo(existing["phone"])
                except Exception:
                    logger.exception("create_lead: не вернула из архива %s — лид все равно открываем", existing["phone"])
            return {"existed": True, "phone": existing["phone"],
                    "name": existing.get("name") or existing.get("whatsapp_name")}
        row = await db.create_manual_lead(key, name=name, interest=interest, came_from=came_from,
                                          added_by=who, tg_username=tg)
        if row is None:  # кто-то завёл этот номер секундой раньше
            return {"existed": True, "phone": key, "name": name}
        # ведёт тот, кто завёл, если он ведёт созвоны (Аня/Рита); Арина заводит — без ответственного
        import crm_calls_api
        if who and who in crm_calls_api.team_names():
            await db.set_lead_owner(key, who)
        note = (body.note or "").strip()
        if note:
            await db.add_lead_note(key, note[:2000])
        await db.log_manager_action(key, "created", _actor(user),
                                    meta={k: v for k, v in (("from", came_from), ("by", who)) if v})
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("create_lead", e)
    return {"existed": False, "phone": key, "name": name}


# ===== гости ивента =====

def _guest_out(r: dict) -> dict:
    g = r.get("guest") or {}
    return {
        "phone": r.get("phone"),
        "name": r.get("name") or r.get("whatsapp_name") or None,
        "age": r.get("age"), "profession": r.get("profession"), "city": r.get("city"),
        "funnelStage": r.get("funnel_stage") or funnel.DEFAULT_STAGE,
        "hasPhoto": bool(r.get("photo_received")),
        "telegram": r.get("tg_username") or None,
        "status": g.get("status"),
        "by": g.get("by"), "at": g.get("at"), "note": g.get("note"),
    }


_EVENT_INFO_KEYS = ["event_active", "event_date", "event_start", "event_end", "event_address",
                    "event_price_member", "event_price_nonmember", "event_price_old", "event_link", "invitation_url",
                    event_guests.CAPACITY_KEY]


@router.get("/event/guests")
async def get_guests(_: dict = Depends(require_admin)) -> dict:
    """Карточка ивента и список гостей текущей даты. counts — по статусам; taken — занятые места."""
    _require_db()
    try:
        s = await db.get_settings(_EVENT_INFO_KEYS)
        date = (s.get("event_date") or "").strip()
        rows = await db.list_event_guests(date) if date else []
    except Exception as e:
        await _alert_500("get_guests", e)
    guests = [_guest_out(r) for r in rows]
    counts = {st: 0 for st in event_guests.STATUSES}
    for g in guests:
        if g["status"] in counts:
            counts[g["status"]] += 1
    return {
        "event": {
            "active": s.get("event_active") == "1",
            "date": date,
            "start": s.get("event_start") or "",
            "end": s.get("event_end") or "",
            "address": s.get("event_address") or "",
            # форма ивента пишет цену в event_price_nonmember (member оставлен пустым)
            "price": s.get("event_price_nonmember") or s.get("event_price_member") or "",
            "priceOld": s.get("event_price_old") or "",
            "link": s.get("event_link") or "",
            "image": s.get("invitation_url") or "",
            "capacity": event_guests.parse_capacity(s.get(event_guests.CAPACITY_KEY)),
        },
        "counts": counts,
        "taken": sum(counts[st] for st in event_guests.TAKES_SEAT),
        "guests": guests,
    }


class GuestIn(BaseModel):
    status: Optional[str] = None   # None — убрать из списка
    note: Optional[str] = None


@router.put("/lead/{phone}/event-guest")
async def put_guest(phone: str, body: GuestIn, user: dict = Depends(require_admin)) -> dict:
    _require_db()
    if body.status is not None and body.status not in event_guests.STATUSES:
        raise HTTPException(status_code=422, detail="unknown status")
    p = _norm_phone(phone)
    try:
        lead = await db.get_lead_by_phone(p)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        p = lead.get("phone") or p
        date = await event_guests.current_event_date()
        if not date:
            raise HTTPException(status_code=409, detail="Сначала укажи дату ивента")
        await event_guests.mark(p, body.status, by=_team_name(user), note=(body.note or "").strip() or None,
                                event_date=date)
        await db.log_manager_action(p, "event_guest", _actor(user), meta={"status": body.status, "date": date})
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("put_guest", e)
    return {"ok": True, "status": body.status}


class CapacityIn(BaseModel):
    capacity: Optional[int] = None


@router.put("/event/capacity")
async def put_capacity(body: CapacityIn, _: dict = Depends(require_admin)) -> dict:
    _require_db()
    if body.capacity is not None and not (1 <= body.capacity <= 10000):
        raise HTTPException(status_code=422, detail="capacity 1..10000")
    try:
        await db.set_setting(event_guests.CAPACITY_KEY, str(body.capacity) if body.capacity else "")
    except Exception as e:
        await _alert_500("put_capacity", e)
    return {"capacity": body.capacity}


# ===== прошедшие созвоны =====

def _past_out(r: dict) -> dict:
    amount = r.get("amount")
    return {
        "phone": r.get("phone"),
        "name": r.get("name") or r.get("whatsapp_name") or None,
        "age": r.get("age"), "profession": r.get("profession"), "city": r.get("city"),
        "funnelStage": r.get("funnel_stage") or funnel.DEFAULT_STAGE,
        "funnelStageLabel": funnel.stage_label(r.get("funnel_stage")),
        "at": _iso(r.get("at")),
        "assignee": r.get("videocall_assignee") or None,
        "hasPhoto": bool(r.get("photo_received")),
        "callId": r.get("call_id"),
        "recordingStatus": r.get("recording_status"),
        "outcome": r.get("outcome"),
        "outcomeReason": r.get("outcome_reason"),
        "amount": float(amount) if amount is not None else None,
        "durationSec": r.get("duration_sec"),
    }


@router.get("/calls/past")
async def past_calls(offset: int = Query(0, ge=0, le=100000), _: dict = Depends(require_admin)) -> dict:
    _require_db()
    try:
        rows, more = await db.list_past_calls(datetime.now(timezone.utc), limit=100, offset=offset)
    except Exception as e:
        await _alert_500("past_calls", e)
    return {"calls": [_past_out(r) for r in rows], "hasMore": more}


@router.post("/lead/{phone}/photo-review/{accion}")
async def photo_review(phone: str, accion: str, user: dict = Depends(require_admin)) -> dict:
    """Пограничное фото ждет решения человека (2026-12-07): те же три кнопки, что в Telegram. Итог: ok | ya | stop."""
    if accion not in ("ok", "otra", "no"):
        raise HTTPException(status_code=404, detail="Unknown action")
    _require_db()
    p = _norm_phone(phone)
    try:
        st = await actions.decidir_foto(p, accion)
        if st == "no_lead":
            raise HTTPException(status_code=404, detail="Lead not found")
        await db.log_manager_action(p, f"photo_{accion}", _actor(user), {"status": st})
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("photo_review", e)
    return {"status": st}


@router.post("/lead/{phone}/red-social/{accion}")
async def red_social_decision(phone: str, accion: str, user: dict = Depends(require_admin)) -> dict:
    """Вместо фото прислал соцсеть, бот ждёт одобрения (2026-11-27). ok — подходит, бот продолжает переписку;
    foto — бот просит фото. Итог — status из actions: ok | manual | ya | stop | error (лид не найден — 404)."""
    if accion not in ("ok", "foto"):
        raise HTTPException(status_code=404, detail="Unknown action")
    _require_db()
    p = _norm_phone(phone)
    try:
        lead = await db.get_lead_by_phone(p)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        res = await (actions.aprobar_red if accion == "ok" else actions.pedir_foto_tras_red)(lead["phone"])
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("red_social_decision", e)
    if res == "no_lead":
        raise HTTPException(status_code=404, detail="Lead not found")
    if res in ("ok", "manual"):
        try:                                       # в ленту карточки; сбой записи не отменяет решения
            await db.log_manager_action(lead["phone"], f"red_social_{accion}", _team_name(user) or "crm")
        except Exception:
            logger.exception("red_social_decision: не записала в историю [%s]", lead["phone"])
    return {"status": res}
