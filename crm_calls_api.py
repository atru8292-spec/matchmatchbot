"""API CRM: записи созвонов (разбор и итог), бриф перед созвоном, ответственный за лида, задачи.

Роуты /api/mini/* (как mini_api), каждый — под Depends(require_admin). Наружу camelCase, даты ISO-8601.
Обработка записи (расшифровка + разбор) — в calls.py, запускается в фоне: загрузка сразу отвечает 202,
статус созвона виден в списке (processing → done | failed).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import calls
import crm_auth
import deals
import db
import gcal
import escalation
from mini_api import _actor, _alert_500, _iso, _norm_phone, _team_name
from mini_auth import require_admin

logger = logging.getLogger("crm_calls_api")

router = APIRouter(prefix="/api/mini", tags=["crm-calls"])

CDMX = calls.CDMX
_READ_CHUNK = 1024 * 1024
TITLE_MAX = 500
# Сколько записей может ждать/идти в обработке разом: каждая до 200 МБ в памяти до конца разбора.
MAX_IN_FLIGHT = 4

# Фоновые обработки записей: сильные ссылки, иначе сборщик мусора может прибить задачу на полпути.
_background: set[asyncio.Task] = set()


def _task_done(task: asyncio.Task) -> None:
    _background.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        # process_call сам ловит всё; сюда попадает только совсем неожиданное
        logger.error("фоновая обработка созвона упала: %r", exc, exc_info=exc)


def start_processing(call_id: int, raw: bytes | bytearray, filename: str) -> asyncio.Task:
    """Запустить calls.process_call в фоне (ответ клиенту не ждёт обработку)."""
    task = asyncio.create_task(calls.process_call(call_id, raw, filename))
    _background.add(task)
    task.add_done_callback(_task_done)
    return task


def _require_db() -> None:
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")


async def _lead_or_404(phone: str) -> dict:
    """Лид по номеру из пути (любая форма номера) или 404."""
    p = _norm_phone(phone)
    try:
        lead = await db.get_lead_by_phone(p)
    except Exception as e:
        await _alert_500("lead_lookup", e)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    return lead


def _parse_when(raw: str | None, field: str) -> datetime | None:
    """ISO-дата/время из запроса. Без часового пояса — время Мехико. Мусор → 422."""
    if raw is None or not str(raw).strip():
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{field}: invalid date")
    return dt.replace(tzinfo=CDMX) if dt.tzinfo is None else dt


def _default_call_at(lead: dict, now: datetime) -> datetime:
    """Когда был созвон, если не сказали: записанный videocall_at, если он уже прошёл, иначе сейчас."""
    at = lead.get("videocall_at")
    if isinstance(at, datetime):
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if at <= now:
            return at
    return now


def team_names() -> set[str]:
    """Кто ведёт лидов и созвоны (Аня / Рита, как gcal.ASSIGNEES) — допустимые ответственные и
    исполнители задач. Арины тут нет: созвоны она не ведёт (владелица 2026-11-27)."""
    import gcal
    return {name for name, _color in gcal.ASSIGNEES}


def _check_team_name(name: str | None, field: str) -> str | None:
    name = (name or "").strip() or None
    if name is not None and name not in team_names():
        raise HTTPException(status_code=422, detail=f"{field}: unknown team member")
    return name


def cdmx_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """Начало сегодняшнего дня по Мехико и начало завтрашнего (границы «сегодня»/«просрочено»)."""
    local_day = now.astimezone(CDMX).date()
    start = datetime.combine(local_day, time(0), tzinfo=CDMX)
    end = datetime.combine(local_day + timedelta(days=1), time(0), tzinfo=CDMX)
    return start, end


# ───────────────────────── созвоны ─────────────────────────

@router.post("/lead/{phone}/calls/upload", status_code=202)
async def upload_call(phone: str, file: UploadFile = File(...), callAt: Optional[str] = Form(None),
                      user: dict = Depends(require_admin)):
    """Загрузить запись созвона (multipart: file, необязательно callAt ISO). Обработка — в фоне.

    Созвон привязывается к callAt, иначе к прошедшему videocall_at лида, иначе к «сейчас». Если около этого
    времени (±3 ч) уже есть строка без записи (только итог) или с упавшей обработкой — запись ложится в неё."""
    _require_db()
    lead = await _lead_or_404(phone)
    stored = lead["phone"]
    if not calls.is_supported(file.filename, file.content_type):
        raise HTTPException(status_code=422,
                            detail="Формат не поддерживается: нужна аудио- или видеозапись (mp3, m4a, ogg, wav, mp4…)")
    call_at = _parse_when(callAt, "callAt") or _default_call_at(lead, datetime.now(timezone.utc))
    if len(_background) >= MAX_IN_FLIGHT:
        raise HTTPException(status_code=429,
                            detail="Сейчас обрабатываются другие записи — попробуй через несколько минут")
    # читаем кусками: больше лимита — сразу 413, не держим в памяти гигабайты
    buf = bytearray()
    while True:
        part = await file.read(_READ_CHUNK)
        if not part:
            break
        buf.extend(part)
        if len(buf) > calls.MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413,
                                detail=f"Файл больше {calls.MAX_UPLOAD_BYTES // (1024 * 1024)} МБ")
    if not buf:
        raise HTTPException(status_code=422, detail="Пустой файл")
    try:
        # запись этого созвона уже в обработке (двойной клик, повторная загрузка) — вторую платную не запускаем
        if await db.find_call_near(stored, call_at, statuses=("processing",)):
            raise HTTPException(status_code=409, detail="Запись этого созвона уже обрабатывается")
        row = await db.find_call_near(stored, call_at, statuses=("none", "failed"))
        if row:
            row = await db.update_lead_call(row["id"], status="processing", error=None)
        else:
            row = await db.create_lead_call(stored, call_at, status="processing",
                                            created_by=_team_name(user))
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("upload_call", e)
    # bytearray как есть (без копии в bytes): иначе на 200 МБ в пике было бы 400 МБ памяти
    start_processing(row["id"], buf, file.filename or "call")
    logger.info("созвон #%s: запись %.1f МБ от %s — в обработку", row["id"], len(buf) / 1024 / 1024, _actor(user))
    return JSONResponse(status_code=202, content={"call": calls.call_record(row)})


@router.get("/lead/{phone}/calls")
async def list_lead_calls(phone: str, _: dict = Depends(require_admin)) -> dict:
    """Созвоны лида, новые сверху (без расшифровки)."""
    _require_db()
    lead = await _lead_or_404(phone)
    try:
        rows = await db.list_lead_calls(lead["phone"])
    except Exception as e:
        await _alert_500("list_lead_calls", e)
    return {"calls": [calls.call_record(r) for r in rows]}


@router.get("/calls/item/{call_id}")
async def get_call(call_id: int, _: dict = Depends(require_admin)) -> dict:
    """Один созвон с расшифровкой."""
    _require_db()
    try:
        row = await db.get_lead_call(call_id, with_transcript=True)
    except Exception as e:
        await _alert_500("get_call", e)
    if not row:
        raise HTTPException(status_code=404, detail="Call not found")
    return calls.call_record(row, with_transcript=True)


class FollowUpIn(BaseModel):
    title: str
    dueAt: Optional[str] = None
    assignee: Optional[str] = None


class OutcomeIn(BaseModel):
    outcome: str
    reason: Optional[str] = None
    amount: Optional[float] = None
    currency: Optional[str] = None
    callId: Optional[int] = None
    # «Что дальше» (шаг 7, 2026-11-27): задача сразу с итогом — «написать через 3 дня», «предложить ивент»
    task: Optional[FollowUpIn] = None
    # что купил/обсуждали: подбор или ивент (сделка в своей воронке). Пусто — по интересу лида
    product: Optional[str] = None


def _follow_up_assignee(lead: dict, wanted: str | None) -> str | None:
    """Кому задача после созвона: кого выбрали; иначе кто вёл созвон; иначе кто ведёт лида (только Аня/Рита)."""
    if wanted:
        return _check_team_name(wanted, "task.assignee")
    team = team_names()
    extra = lead.get("extra_data") if isinstance(lead.get("extra_data"), dict) else {}
    for name in (lead.get("videocall_assignee") or extra.get("videocall_assignee"), extra.get("owner")):
        if name in team:
            return name
    return None


async def record_outcome(lead: dict, outcome: str, *, by: str | None, actor: str, call_id: int | None = None,
                         product: str | None = None, amount: Decimal | None = None, currency: str | None = None,
                         reason: str | None = None) -> dict:
    """Итог созвона: строка созвона, этап, сделка, журнал. Общая для CRM и сообщения «Как прошел созвон?»
    в Telegram (post_call, 2026-12-02). call_id — в эту строку; без него — в созвон около прошедшего
    videocall_at (или сейчас), если такой строки нет — новая. Бросает при сбое (вызывающий алертит)."""
    stored = lead["phone"]
    fields = {"outcome": outcome, "outcome_reason": reason, "amount": amount, "currency": currency}
    if call_id is not None:
        row = await db.update_lead_call(call_id, **fields)
    else:
        at = _default_call_at(lead, datetime.now(timezone.utc))
        row = await db.find_call_near(stored, at)
        if row:
            row = await db.update_lead_call(row["id"], **fields)
        else:
            row = await db.create_lead_call(stored, at, created_by=by, **fields)
    # выбранный продукт важнее интереса: «купил подбор» у лида с интересом «ивент» — клиент агентства
    stage = calls.outcome_stage(outcome, product or lead.get("interest"))
    if stage:
        await db.set_funnel_stage(stored, stage, meta={"source": "call_outcome", "call_id": row["id"]})
    # сделка (план Риты): купил → won, не купил → lost с причиной, остальное — сделка в работе
    result = {"bought": "won", "not_bought": "lost"}.get(outcome, "open")
    await deals.record_result_safe(
        stored, result=result, lead=lead, product=product,
        amount=amount if result == "won" else None, currency=currency,
        reason=reason, owner=_follow_up_assignee(lead, None), by=by, source="call")
    if outcome == "thinking" and (product or deals.product_for(lead)) == "event":
        # ивент: был звонок, ждет оплаты — напоминания через 2 и 5 дней (scheduler, 2026-12-07, вариант «б»)
        await deals.poner_etapa(stored, product="event", status="proposal", lead=lead, by=by, source="call")
    await db.log_manager_action(stored, "call_outcome", actor, meta={"outcome": outcome, "call_id": row["id"]})
    return row


@router.post("/lead/{phone}/calls/outcome")
async def set_call_outcome(phone: str, body: OutcomeIn, user: dict = Depends(require_admin)) -> dict:
    """Итог созвона. callId — в эту строку; без него — в созвон около прошедшего videocall_at (или сейчас),
    если такой строки нет — новая. Купил → клиент агентства / гость ивента; не купил → «Не купил»."""
    _require_db()
    if body.outcome not in calls.OUTCOMES:
        raise HTTPException(status_code=422, detail="outcome: unknown value")
    if body.product is not None and body.product not in deals.PRODUCTS:
        raise HTTPException(status_code=422, detail="product: agency | event")
    amount = None
    if body.amount is not None:
        try:
            amount = Decimal(str(body.amount))
        except InvalidOperation:
            raise HTTPException(status_code=422, detail="amount: invalid")
        if not amount.is_finite() or amount < 0:
            raise HTTPException(status_code=422, detail="amount: invalid")
    currency = (body.currency or "").strip().upper() or None
    if currency is not None and (len(currency) != 3 or not currency.isalpha()):
        raise HTTPException(status_code=422, detail="currency: expected 3 letters (USD, MXN…)")
    fields = {"outcome": body.outcome, "outcome_reason": (body.reason or "").strip() or None,
              "amount": amount, "currency": currency}
    task_title, task_due = None, None
    if body.task is not None:
        task_title = (body.task.title or "").strip()
        if not task_title:
            raise HTTPException(status_code=422, detail="task.title required")
        if len(task_title) > TITLE_MAX:
            raise HTTPException(status_code=422, detail=f"task.title: max {TITLE_MAX} characters")
        task_due = _parse_when(body.task.dueAt, "task.dueAt")
    lead = await _lead_or_404(phone)
    stored = lead["phone"]
    task_assignee = _follow_up_assignee(lead, body.task.assignee if body.task else None) if body.task else None
    task_row = None
    try:
        if body.callId is not None:
            row = await db.get_lead_call(body.callId, with_transcript=False)
            if not row or row.get("lead_phone") != stored:
                raise HTTPException(status_code=404, detail="Call not found")
        row = await record_outcome(lead, body.outcome, by=_team_name(user), actor=_actor(user),
                                   call_id=body.callId, product=body.product, amount=amount, currency=currency,
                                   reason=fields["outcome_reason"])
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("set_call_outcome", e)
    # задача — отдельно: итог уже сохранён, сбой задачи не должен выглядеть как «не сохранилось» (ревью)
    task_failed = False
    if task_title:
        try:
            task_row = await db.create_lead_task(stored, task_title, due_at=task_due, assignee=task_assignee,
                                                 source="call", created_by=_team_name(user))
        except Exception as e:
            logger.exception("follow-up task failed: %s", stored)
            await escalation.notify_error("crm_calls_api.follow_up_task", repr(e), stored)
            task_failed = True
    return {"call": calls.call_record(row), "task": task_item(task_row) if task_row else None,
            "taskFailed": task_failed}


@router.post("/lead/{phone}/brief")
async def call_brief(phone: str, user: dict = Depends(require_admin)) -> dict:
    """Свежий бриф перед созвоном (на языке CRM того, кто нажал) (последние сообщения + факты + заметки + прошлые разборы)."""
    _require_db()
    lead = await _lead_or_404(phone)
    stored = lead["phone"]
    try:
        messages = await db.get_conversation_history(stored, limit=calls.BRIEF_MESSAGES)
        notes = await db.get_lead_notes(stored)
    except Exception as e:
        await _alert_500("call_brief", e)
    try:
        past_calls = await db.list_lead_calls(stored)
    except Exception:
        logger.exception("бриф: прошлые созвоны не прочитались — без них")
        past_calls = []
    try:
        import post_call
        text = await calls.make_brief(lead, messages, notes, past_calls, lang=await post_call.lang_of(user.get("id")))
    except Exception as e:
        logger.exception("бриф перед созвоном не получился: %s", stored)
        await escalation.notify_error("crm_calls_api.call_brief", repr(e), stored)
        raise HTTPException(status_code=502, detail="Не получилось подготовить бриф, попробуй ещё раз")
    return {"text": text}


# ───────────────────────── ответственный ─────────────────────────

class OwnerIn(BaseModel):
    owner: Optional[str] = None


@router.put("/lead/{phone}/owner")
async def set_owner(phone: str, body: OwnerIn, user: dict = Depends(require_admin)) -> dict:
    """Ответственный за лида (Арина / Аня / Рита) или null — снять. Хранится в leads.extra_data.owner."""
    _require_db()
    owner = _check_team_name(body.owner, "owner")
    lead = await _lead_or_404(phone)
    stored = lead["phone"]
    try:
        if not await db.set_lead_owner(stored, owner):
            raise HTTPException(status_code=404, detail="Lead not found")
        await db.log_manager_action(stored, "owner", _actor(user), meta={"owner": owner})
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("set_owner", e)
    return {"owner": owner}


# ───────────────────────── задачи ─────────────────────────

def task_item(row: dict) -> dict:
    """Строка lead_tasks (+ имя лида) → TaskItem."""
    return {
        "id": row.get("id"),
        "phone": row.get("lead_phone"),
        "leadName": row.get("lead_name"),
        "title": row.get("title"),
        "dueAt": _iso(row.get("due_at")),
        "assignee": row.get("assignee"),
        "doneAt": _iso(row.get("done_at")),
        "createdAt": _iso(row.get("created_at")),
    }


@router.get("/tasks")
async def list_tasks(view: str = Query("today"), assignee: Optional[str] = Query(None),
                     _: dict = Depends(require_admin)) -> dict:
    """Задачи: today / overdue (по дню Мехико) / upcoming (позже и без срока) / done; по желанию — исполнителя."""
    _require_db()
    if view not in db.TASK_VIEWS:
        raise HTTPException(status_code=422, detail="view: today|overdue|upcoming|done")
    start, end = cdmx_day_bounds(datetime.now(timezone.utc))
    try:
        rows = await db.list_tasks(view, start, end, assignee=(assignee or "").strip() or None)
    except Exception as e:
        await _alert_500("list_tasks", e)
    return {"tasks": [task_item(r) for r in rows]}


class TaskIn(BaseModel):
    title: str
    dueAt: Optional[str] = None
    assignee: Optional[str] = None


@router.post("/lead/{phone}/tasks")
async def add_task(phone: str, body: TaskIn, user: dict = Depends(require_admin)) -> dict:
    """Новая задача по лиду. dueAt — ISO (без пояса — время Мехико)."""
    _require_db()
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=422, detail="title required")
    if len(title) > TITLE_MAX:
        raise HTTPException(status_code=422, detail=f"title: max {TITLE_MAX} characters")
    due_at = _parse_when(body.dueAt, "dueAt")
    assignee = _check_team_name(body.assignee, "assignee")
    if assignee is None and "assignee" not in body.model_fields_set:
        # кому — не сказали (CRM в Telegram не знает, кто вошел): тому, кто ставит, если он ведет лидов (2026-12-08)
        me = _team_name(user)
        assignee = me if me in {n for n, _ in gcal.ASSIGNEES} else None
    lead = await _lead_or_404(phone)
    try:
        row = await db.create_lead_task(lead["phone"], title, due_at=due_at, assignee=assignee,
                                        source="manual", created_by=_team_name(user))
    except Exception as e:
        await _alert_500("add_task", e)
    return {"task": task_item(row)}


@router.post("/tasks/{task_id}/done")
async def complete_task(task_id: int, _: dict = Depends(require_admin)) -> dict:
    """Отметить задачу сделанной."""
    _require_db()
    try:
        row = await db.complete_task(task_id)
    except Exception as e:
        await _alert_500("complete_task", e)
    if not row:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task_item(row)}


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: int, _: dict = Depends(require_admin)) -> dict:
    """Удалить задачу."""
    _require_db()
    try:
        ok = await db.delete_task(task_id)
    except Exception as e:
        await _alert_500("delete_task", e)
    if not ok:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"deleted": task_id}
