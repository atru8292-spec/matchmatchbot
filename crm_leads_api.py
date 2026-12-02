"""CRM: воронка, смена этапа, правка анкеты (2026-11-26, «как в HubSpot»).

GET  /api/mini/pipeline               — колонки воронки с лидами (до 50 в колонке) и числом
PUT  /api/mini/lead/{phone}/stage     — перенос в этап (из воронки); «Купил» — сумма, «Не купил» — причина
PUT  /api/mini/lead/{phone}/fields    — правка анкеты на месте: имя, возраст, профессия, город, семейное положение, интерес
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import db
import deals
import escalation
import funnel
from mini_auth import require_admin

logger = logging.getLogger("matchmatch.crm_leads_api")
router = APIRouter(prefix="/api/mini", tags=["crm-leads"])

# Колонки воронки: ключ, подпись, этап при переносе сюда, какие этапы показываем
# Две воронки (документ Риты, как в HubSpot, 2026-11-28): доска лидов — до звонка; после звонка продажа (условия,
# договор, оплата, «Купил/Не купил») — в «Сделках». Лид с открытой сделкой с этой доски уходит.
PIPELINE = (
    ("new", "Новые", "qualifying", ("new", "qualifying")),
    ("photo", "Ждём фото", "photo_pending", ("photo_pending",)),
    ("qualified", "Подходят", "qualified", ("qualified",)),
    ("pitched", "Узнали цену", "pitched", ("pitched",)),
    ("call", "Созвон назначен", "videocall_set", ("videocall_set",)),
    ("rejected", "Не подошли", "rejected", ("rejected",)),
)

# is_single ставим только по ясному слову и без отрицания («sin pareja», «no casado» — не трогаем)
_SINGLE_RE = re.compile(r"\b(solter[oa]|divorciad[oa]|separad[oa]|viud[oa]|холост|разведен|в разводе|вдов)", re.IGNORECASE)
_NOT_SINGLE_RE = re.compile(r"\b(casad[oa]|женат|замужем|uni[oó]n libre)\b", re.IGNORECASE)
_NEG_RE = re.compile(r"\b(no|sin|не|нет)\b", re.IGNORECASE)


def _norm_phone(phone: str) -> str:
    import mini_api
    return mini_api._norm_phone(phone)


def _team_name_of(user: dict) -> str | None:
    import mini_api
    return mini_api._team_name(user)


def _actor(user: dict) -> str:
    import mini_api
    return mini_api._actor(user)


# «Новые» в воронке — только с движением за 30 дней; остальные по кнопке «Показать старых» (?old=1)
NEW_ACTIVE_DAYS = 30


@router.get("/pipeline")
async def pipeline(old: bool = False, _: dict = Depends(require_admin)) -> dict:
    import mini_api
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")
    cols = []
    try:
        for key, label, stage, stages in PIPELINE:
            col: dict = {"key": key, "label": label, "stage": stage}
            if key == "new" and not old:
                rows, total = await db.pipeline_leads(list(stages), active_days=NEW_ACTIVE_DAYS,
                                                      without_open_deal=True)
                _, everyone = await db.pipeline_leads(list(stages), limit=0, without_open_deal=True)
                col["older"] = max(everyone - total, 0)
            else:
                rows, total = await db.pipeline_leads(list(stages), without_open_deal=True)
            col.update({"count": total, "leads": [mini_api._serialize_lead(r) for r in rows]})
            cols.append(col)
    except Exception as e:
        logger.exception("GET /pipeline failed")
        await escalation.notify_error("crm.pipeline", repr(e))
        raise HTTPException(status_code=500, detail="Failed to load pipeline") from e
    return {"columns": cols}


class StageIn(BaseModel):
    stage: str
    reason: Optional[str] = None
    amount: Optional[float] = None


async def change_stage(lead: dict, stage: str, *, actor: str, by: str | None, source: str,
                       reason: str | None = None, amount: float | None = None) -> bool:
    """Перенос лида в этап (CRM и кнопки в Telegram, 2026-12-02). «Купил»/«Не купил» — еще и сделка.
    Бросает при сбое (вызывающий алертит)."""
    p = lead["phone"]
    meta = {"by": actor, "source": source}
    if reason:
        meta["reason"] = reason[:300]
    if amount is not None:
        meta["amount"] = amount
    changed = await db.set_funnel_stage(p, stage, meta)
    if stage in ("client_agency", "event_attended", "lost"):
        # сделка (план Риты, 2026-11-27): клиент агентства → подбор, билет → ивент, не купил — по интересу
        product = {"client_agency": "agency", "event_attended": "event"}.get(stage)
        await deals.record_result_safe(
            p, result="lost" if stage == "lost" else "won", lead=lead, product=product,
            amount=amount, reason=reason, by=by, source="pipeline" if source == "crm" else source)
    await db.log_manager_action(p, "stage", actor,
                                meta={"stage": stage, **{k: v for k, v in meta.items() if k in ("reason", "amount")}})
    return changed


@router.put("/lead/{phone}/stage")
async def set_stage(phone: str, body: StageIn, user: dict = Depends(require_admin)) -> dict:
    """Перенос лида в этап. «Купил»/«Не купил» — ещё и сделка (таблица deals: сумма/причина, deals.record_result)."""
    if body.stage not in funnel.FUNNEL_STAGES:
        raise HTTPException(status_code=422, detail="unknown stage")
    if body.amount is not None and (body.amount < 0 or body.amount > 10_000_000):
        raise HTTPException(status_code=422, detail="bad amount")
    p = _norm_phone(phone)
    try:
        lead = await db.get_lead_by_phone(p)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        p = lead.get("phone") or p
        changed = await change_stage(lead, body.stage, actor=_actor(user), by=_team_name_of(user), source="crm",
                                     reason=body.reason, amount=body.amount)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("PUT stage failed: %s", p)
        await escalation.notify_error("crm.set_stage", repr(e), p)
        raise HTTPException(status_code=500, detail="Action failed") from e
    return {"ok": True, "changed": changed, "stage": body.stage, "label": funnel.stage_label(body.stage)}


class FieldsIn(BaseModel):
    name: Optional[str] = None
    age: Optional[int] = None
    profession: Optional[str] = None
    city: Optional[str] = None
    maritalStatus: Optional[str] = None
    interest: Optional[str] = None
    source: Optional[str] = None          # метка ссылки (lead_links); пусто — стереть


@router.put("/lead/{phone}/fields")
async def set_fields(phone: str, body: FieldsIn, user: dict = Depends(require_admin)) -> dict:
    """Правка анкеты из CRM. Передаются только изменённые поля; пустая строка — стереть.
    Семейное положение заодно ставит is_single (separado/divorciado/viudo — холост, как у бота)."""
    raw = body.model_dump(exclude_unset=True)
    fields: dict = {}
    for k, v in raw.items():
        if isinstance(v, str):
            v = v.strip()[:120] or None
        if k == "age":
            if v is not None and not (18 <= int(v) <= 99):
                raise HTTPException(status_code=422, detail="age must be 18..99")
            fields["age"] = v
        elif k == "interest":
            if v not in (None, "event", "agency", "both"):
                raise HTTPException(status_code=422, detail="interest must be event|agency|both")
            fields["interest"] = v
        elif k == "source":
            import lead_links
            if v is not None and lead_links.norm_code(v) != v.strip().lower():
                raise HTTPException(status_code=422, detail="source: latin letters, digits, _ and -")
            fields["source_campaign"] = lead_links.norm_code(v) if v else None
        elif k == "maritalStatus":
            fields["marital_status"] = v
            if v and not _NEG_RE.search(v):
                if _SINGLE_RE.search(v):
                    fields["is_single"] = True
                elif _NOT_SINGLE_RE.search(v):
                    fields["is_single"] = False
        else:
            fields[k] = v
    if not fields:
        raise HTTPException(status_code=422, detail="nothing to update")
    p = _norm_phone(phone)
    try:
        lead = await db.get_lead_by_phone(p)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        await db.update_lead_fields(lead.get("phone") or p, **fields)
        await db.log_manager_action(lead.get("phone") or p, "fields", _actor(user))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("PUT fields failed: %s", p)
        await escalation.notify_error("crm.set_fields", repr(e), p)
        raise HTTPException(status_code=500, detail="Action failed") from e
    return {"ok": True, "updated": sorted(fields)}


# ===== Дубли (документ Риты, 2026-11-28): один человек написал и в Telegram, и с телефона =====

_REASON_RU = {"phone": "тот же номер", "email": "та же почта", "name": "то же имя и возраст"}


@router.get("/lead/{phone}/duplicates")
async def lead_duplicates(phone: str, _: dict = Depends(require_admin)) -> dict:
    """Возможные дубли этой карточки — плашка в карточке «возможно, это тот же человек»."""
    import mini_api
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")
    p = _norm_phone(phone)
    try:
        lead = await db.get_lead_by_phone(p)
        rows = await db.find_duplicates((lead or {}).get("phone") or p) if lead else []
    except Exception as e:
        logger.exception("GET duplicates failed: %s", p)
        await escalation.notify_error("crm.duplicates", repr(e), p)
        raise HTTPException(status_code=500, detail="Failed to load duplicates") from e
    return {"duplicates": [{
        "phone": r["phone"], "name": r["name"], "age": r["age"], "stage": r["funnel_stage"],
        "stageLabel": funnel.stage_label(r["funnel_stage"]), "channel": "telegram" if r["phone"].startswith("tg_") else "whatsapp",
        "lastInboundAt": mini_api._iso(r["last_inbound_at"]), "reasons": r["reasons"],
        "reasonText": ", ".join(_REASON_RU[x] for x in r["reasons"]),
    } for r in rows]}


class MergeIn(BaseModel):
    other: str     # карточка, которая вольется в эту и исчезнет


@router.post("/lead/{phone}/merge")
async def merge(phone: str, body: MergeIn, user: dict = Depends(require_admin)) -> dict:
    """Объединить: переписка, заметки, звонки, сделки, задачи второй карточки — в эту; вторая удаляется.
    Только если вторая правда в списке возможных дублей (случайно слить чужого человека нельзя)."""
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")
    p, o = _norm_phone(phone), _norm_phone(body.other)
    try:
        lead = await db.get_lead_by_phone(p)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")
        main = lead.get("phone") or p
        dups = {d["phone"] for d in await db.find_duplicates(main)}
        if o not in dups:
            raise HTTPException(status_code=422, detail="not a duplicate of this lead")
        if await db.is_whitelisted(main) or await db.is_whitelisted(o):
            raise HTTPException(status_code=409, detail="agency client: merge by hand")   # whitelist не трогаем
        # остается Telegram-карточка: бот работает в Telegram, ее ключ нельзя терять
        if o.startswith("tg_") and not main.startswith("tg_"):
            main, o = o, main
        res = await db.merge_leads(main, o)
        try:
            import ai_conversation
            for k in (main, o):
                ai_conversation._summary_cache.pop(k, None)
        except Exception:
            logger.exception("merge: кэш сводки не сброшен")
        if not res:
            raise HTTPException(status_code=404, detail="Lead not found")
        await db.log_manager_action(main, "merge", _actor(user), meta={"from": o, "filled": res["filled"]})
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("POST merge failed: %s <- %s", p, o)
        await escalation.notify_error("crm.merge", repr(e), p)
        raise HTTPException(status_code=500, detail="Action failed") from e
    return {"ok": True, **res}
