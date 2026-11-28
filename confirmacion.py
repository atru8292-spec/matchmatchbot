"""Подтверждение звонка утром в день звонка (шаг 3 плана Риты, решения владелицы 2026-11-26).

Только Telegram: к утреннему напоминанию «buenos dias! tenemos una llamada hoy a las 9am» — кнопки
«✅ Confirmo / 🕐 Cambiar horario / ❌ Cancelar». В WhatsApp кнопок нет: там текст как раньше, ответ
лида ведёт AI.

Состояние — в leads.extra_data.call_confirm (без новой колонки):
    {"estado": "pendiente|confirmado|cambio|cancelado", "at": <время звонка ISO>, "enviado": <ISO>,
     "alertado": true}
«Ждём ответа» — только пока at совпадает с videocall_at (перенос → новая бронь → старое ожидание
не считается) и звонок ещё впереди.

Ответ лида (кнопка или короткое «si / confirmo / cancelar»):
- Confirmo — «perfecto, nos vemos 🤍», команде «подтвердил»;
- Cancelar — событие убираем из календаря, бронь снимаем, стадия «Квалифицирован», лиду мягкий ответ,
  команде алерт;
- Cambiar horario — команде алерт, а сам перенос ведёт AI (как любой «давай в другое время»).
Ручной режим (Аня ведёт сама): лиду ничего, звонок не трогаем — только алерт команде.
Нет ответа за час до звонка (ответ своими словами — тоже ответ; и не раньше чем через 30 мин после напоминания) — алерт «не подтвердил»;
звонок не отменяется.

Кому алерты: всем (команде, как остальные business-алерты); лид-тестер — только в чат разработки
(«на тестах только мне», владелица 2026-11-26).
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone

import db
import escalation
import gcal
import sender
from phones import is_tg

logger = logging.getLogger("matchmatch.confirmacion")

CONFIRMO, CAMBIAR, CANCELAR = "✅ Confirmo", "🕐 Cambiar horario", "❌ Cancelar"
LABELS = (CONFIRMO, CAMBIAR, CANCELAR)
TECLADO = {
    "keyboard": [[{"text": CONFIRMO}], [{"text": CAMBIAR}, {"text": CANCELAR}]],
    "resize_keyboard": True,
    "one_time_keyboard": True,
}

RESP_CONFIRMO = "perfecto, nos vemos 🤍"
RESP_CANCELAR = "ok, sin problema. si quieres agendar otro día, aquí estoy"
# «Cambiar horario» в ручном режиме: AI не отвечает, поэтому бот только спрашивает удобное время, переносит человек
RESP_CAMBIAR_MANUAL = "claro! que día y hora te quedan mejor?"

SIN_RESPUESTA_ANTES = timedelta(hours=1)      # «не подтвердил» — за час до звонка
SIN_RESPUESTA_MIN_ESPERA = timedelta(minutes=30)  # но не раньше чем через 30 мин после напоминания

# короткие ответы своими словами — только целиком (длинное «si pero mejor a las 5» ведёт AI)
_FIN = r"[\s!.,👍🤍🙌😊]*$"
_SI_RE = re.compile(r"^(?:si|claro|confirmo|confirmado|ok|okey|okay|va|vale|perfecto|de acuerdo|listo|"
                    r"ahi estare|alli estare|nos vemos|si ahi estare|si claro)" + _FIN)
_CANCELAR_RE = re.compile(r"^(?:cancelar|cancelo|cancela|cancelala|cancelar la llamada|cancela la llamada)" + _FIN)
_CAMBIAR_RE = re.compile(r"^(?:cambiar horario|cambiar el horario|cambiar de horario|cambiar la hora)" + _FIN)


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFKD", (texto or "").strip().lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def accion(texto: str) -> str | None:
    """'confirmo' | 'cambiar' | 'cancelar' | None — по кнопке или короткому ответу целиком."""
    t = (texto or "").strip()
    if t == CONFIRMO:
        return "confirmo"
    if t == CAMBIAR:
        return "cambiar"
    if t == CANCELAR:
        return "cancelar"
    n = _norm(t)
    if _CANCELAR_RE.match(n):
        return "cancelar"
    if _CAMBIAR_RE.match(n):
        return "cambiar"
    if _SI_RE.match(n):
        return "confirmo"
    return None


def _as_dt(v) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, str) and v:
        try:
            d = datetime.fromisoformat(v)
        except ValueError:
            return None
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return None


def estado(lead: dict | None) -> dict:
    extra = (lead or {}).get("extra_data") or {}
    cc = extra.get("call_confirm") if isinstance(extra, dict) else None
    return cc if isinstance(cc, dict) else {}


def esperando(lead: dict | None, now: datetime) -> bool:
    """Ждём ответа на утреннее напоминание по ЭТОЙ брони и звонок ещё не начался."""
    cc = estado(lead)
    call_at = _as_dt((lead or {}).get("videocall_at"))
    at = _as_dt(cc.get("at"))
    return (cc.get("estado") == "pendiente" and call_at is not None and at is not None
            and abs((call_at - at).total_seconds()) < 60 and now < call_at)


def estado_crm(lead: dict | None) -> str | None:
    """Что ответил лид на утреннее напоминание о ТЕКУЩЕЙ брони (для CRM «Сегодня», план Риты п.7):
    'pendiente' (ждем ответа) | 'confirmado' | 'cambio' (просит перенести) | 'cancelado'; иначе None
    (напоминания еще не было, WhatsApp без кнопок, или статус от прошлой брони)."""
    cc = estado(lead)
    est = cc.get("estado")
    if est not in ("pendiente", "confirmado", "cambio", "cancelado"):
        return None
    call_at = _as_dt((lead or {}).get("videocall_at"))
    at = _as_dt(cc.get("at"))
    if call_at is None or at is None or abs((call_at - at).total_seconds()) >= 60:
        return None
    return est


def teclado_para(phone: str) -> dict | None:
    """Кнопки к утреннему напоминанию — только Telegram."""
    return TECLADO if is_tg(phone) else None


async def _historia(phone: str, estado_: str, call_at) -> None:
    """Каждый ответ на подтверждение — в историю (events «call_confirm»): отчет считает по ней, в call_confirm
    хранится только последнее состояние (документ Риты, 2026-11-28). Сбой записи истории — только лог."""
    try:
        at = call_at.isoformat() if isinstance(call_at, datetime) else (str(call_at) if call_at else None)
        if at:
            await db.log_event_meta(phone, "call_confirm", {"estado": estado_, "at": at})
    except Exception:
        logger.exception("история подтверждения не записана [%s] %s", phone, estado_)


async def antes_de_enviar(phone: str, call_at: datetime, now: datetime) -> None:
    """Перед отправкой напоминания с кнопками — «ждём ответа» (только Telegram). Сначала состояние, потом
    отправка: иначе кнопки у лида есть, а ответ ушёл бы мимо (ревью 2026-11-26). Сбой — исключение:
    вызывающий не шлёт напоминание и повторит на следующем тике."""
    if not is_tg(phone):
        return
    await db.set_call_confirm(phone, {"estado": "pendiente", "at": call_at.isoformat(), "enviado": now.isoformat()})


async def enviado(phone: str, call_at: datetime) -> None:
    """Напоминание с кнопками ушло — в историю для отчета (после отправки, а не до: ревью 2026-11-28)."""
    if is_tg(phone):
        await _historia(phone, "enviado", call_at)


async def no_enviado(phone: str) -> None:
    """Напоминание не ушло — не ждём ответа (повторим на следующем тике)."""
    if is_tg(phone):
        await db.set_call_confirm(phone, {"estado": "no_enviado"})


async def _paso(nombre: str, phone: str, coro) -> bool:
    """Один шаг после первого необратимого действия: сбой — в лог и алерт, но дальше идём (не в AI: иначе
    двойной ответ или «tu llamada sigue en pie» по уже снятой брони — ревью 2026-11-26)."""
    try:
        await coro
        return True
    except Exception as e:
        logger.exception("подтверждение звонка [%s]: шаг %s упал", phone, nombre)
        await escalation.notify_error(f"confirmacion.{nombre}", repr(e), phone)
        return False


async def manejar(phone: str, lead: dict, texto: str, *, manual: bool,
                  now: datetime | None = None) -> bool:
    """Ответ лида на утреннее напоминание. True — обработано, AI не зовём; False — обычный путь."""
    now = now or datetime.now(timezone.utc)
    if not is_tg(phone) or not esperando(lead, now):
        return False
    cc = estado(lead)
    acc = accion(texto)
    if manual and (texto or "").strip() not in LABELS:
        # в ручном режиме — только сами кнопки; «ok» / «va» своими словами может быть ответом Ане на её
        # предложение времени — это её разговор, бот не вмешивается (ревью 2026-11-28)
        acc = None
    if acc is None:
        # ответил своими словами («si, pero llego 10 min tarde») — живой, «не подтвердил» не шлём; ведёт AI
        if not cc.get("respondio"):
            await db.set_call_confirm(phone, {**cc, "respondio": True})
            await _historia(phone, "texto", cc.get("at"))
        return False
    call_at = _as_dt(lead.get("videocall_at"))
    if manual and acc == "cambiar":
        # Кнопки отвечает бот и в ручном режиме (владелица 2026-11-28: после записи чат всегда у человека,
        # и Confirmo / Cancelar уходили впустую). Перенос в ручном режиме AI не ведёт: бот спрашивает удобное
        # время, переносит человек — ему алерт.
        await db.set_call_confirm(phone, {**cc, "estado": "cambio", "respondio": True})
        await _historia(phone, "cambio", cc.get("at"))
        await _paso("respuesta", phone, sender.send(phone, [RESP_CAMBIAR_MANUAL]))
        await _paso("alerta", phone, escalation.notify_call_confirm(lead, "cambiar", call_at, manual=True))
        return True
    if acc == "cambiar":
        # перенос ведёт AI (его инструмент записи сам сдвинет событие) — команде знать заранее
        await db.set_call_confirm(phone, {**cc, "estado": "cambio", "respondio": True})
        await _historia(phone, "cambio", cc.get("at"))
        await _paso("alerta", phone, escalation.notify_call_confirm(lead, "cambiar", call_at))
        return False
    if acc == "confirmo":
        await db.set_call_confirm(phone, {**cc, "estado": "confirmado"})
        await _historia(phone, "confirmado", cc.get("at"))
        await _paso("respuesta", phone, sender.send(phone, [RESP_CONFIRMO]))
        await _paso("alerta", phone, escalation.notify_call_confirm(lead, "confirmo", call_at))
        return True
    # cancelar. Сначала состояние (повторный тап уже не «ждём ответа»), потом календарь.
    # cancel_event глотает сбои Google (только warning) — убрано ли, проверяем по факту
    await _paso("estado", phone, db.set_call_confirm(phone, {**cc, "estado": "cancelado"}))
    await _historia(phone, "cancelado", cc.get("at"))
    quitado = True
    ev = lead.get("videocall_event_id")
    if ev:
        try:
            await gcal.cancel_event(ev, _calendario(lead))
            quitado = not await gcal.event_active(ev, _calendario(lead))
        except Exception:
            logger.exception("отмена звонка [%s]: событие не убралось из календаря", phone)
            quitado = False
    await _paso("reserva", phone, db.clear_videocall_booking(phone))
    await _paso("etapa", phone, db.set_funnel_stage(phone, "qualified", {"reason": "lead_cancelo_llamada"}))
    await _paso("respuesta", phone, sender.send(phone, [RESP_CANCELAR]))
    await _paso("alerta", phone, escalation.notify_call_confirm(lead, "cancelar", call_at, calendario_ok=quitado))
    return True


def _calendario(lead: dict) -> str | None:
    extra = lead.get("extra_data") if isinstance(lead.get("extra_data"), dict) else {}
    return extra.get("videocall_calendar") or None


async def alertar_sin_respuesta(now: datetime | None = None) -> int:
    """«Не подтвердил»: ждём ответа, до звонка ≤ 1 ч и с напоминания прошло ≥ 30 мин. Один раз на бронь."""
    now = now or datetime.now(timezone.utc)
    leads = await db.due_call_confirm_alerts(now, now + SIN_RESPUESTA_ANTES)
    n = 0
    for ld in leads:
        cc = estado(ld)
        enviado = _as_dt(cc.get("enviado"))
        if cc.get("alertado") or cc.get("respondio") or not esperando(ld, now):
            continue
        if enviado and now < enviado + SIN_RESPUESTA_MIN_ESPERA:
            continue
        try:
            await db.set_call_confirm(ld["phone"], {**cc, "alertado": True})
            await _historia(ld["phone"], "sin_respuesta", cc.get("at"))
            await escalation.notify_call_confirm(ld, "sin_respuesta", _as_dt(ld.get("videocall_at")))
            n += 1
        except Exception as e:
            logger.exception("алерт «не подтвердил» [%s] упал", ld.get("phone"))
            await escalation.notify_error("confirmacion.sin_respuesta", repr(e), ld.get("phone"))
    return n
