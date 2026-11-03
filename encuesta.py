"""Опрос после ивента и отзывы гостей (решения владелицы 2026-11-03). По умолчанию выключен:
app_settings post_event_survey_enabled=0; живым гостям — только после её отдельного «да».

1. Накануне ивента, с 18:00 по Мехико, — Ане в Telegram список гостей (стадия «Гость ивента» по текущему ивенту) с
   кнопками «не пришёл» и «Подтвердить список» (manager_bot: enc_no, enc_ok).
2. На следующий день после ивента, с 12:00 по Мехико, — одно сообщение (servicio.ENCUESTA_EVENTO) каждому гостю из
   подтверждённого списка; только если ключ = 1 и Аня подтвердила. Не тем, у кого запрет писать, и никому повторно.
3. Ответ гостя (7 дней после опроса) и отзыв о прошедшем ивенте — бот не отвечает: заметка к лиду (видно в
   мини-CRM), маркер в events; вопрос, жалоба или просьба — алерт Ане сразу, остальное — сводка раз в день в 19:00.
Планировщик зовёт run() каждый тик (бот не на паузе); main — tomar_opinion() до решений по тексту.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
from datetime import date, datetime, timedelta, timezone

import db
import escalation
import memory
import sender
import servicio
import situaciones
from agenda import CDMX

logger = logging.getLogger("matchmatch.encuesta")

KEY = "post_event_survey_enabled"
LISTA_KEY = "post_event_survey_list:{fecha}"          # список Ане ушёл (один раз на ивент)
OK_KEY = "post_event_survey_confirmed:{fecha}"        # Аня подтвердила список
DIGEST_KEY = "post_event_feedback_digest_at"          # последняя сводка отзывов (UTC ISO)
K_EXCLUIDO, K_ENVIADA, K_RESPUESTA = "encuesta_excluido", "encuesta_enviada", "encuesta_respuesta"
HORA_LISTA, HORA_ENVIO, HORA_FIN_ENVIO, HORA_DIGEST = 18, 12, 20, 19
VENTANA = timedelta(days=7)                           # ответы на опрос — отзывы ещё неделю
POR_TICK = 10                                         # не больше за тик (антибан: порциями; тик раз в час)
PAUSA_SEG = (8.0, 20.0)                               # между гостями (тик не блокируется надолго)
PRUEBA = "prueba"                                     # event_date маркера для ручного теста на номер разработки


def nombre_corto(lead: dict) -> str | None:
    """Имя для «Hola Martin!»: имя из анкеты или первое слово имени в WhatsApp, если это слово."""
    for raw in ((lead or {}).get("name"), (lead or {}).get("whatsapp_name")):
        w = (raw or "").strip().split()
        if w and re.fullmatch(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]{2,20}", w[0]):
            return w[0].capitalize()
    return None


def texto(lead: dict) -> str:
    n = nombre_corto(lead)
    return servicio.ENCUESTA_EVENTO.format(nombre=f" {n}" if n else "")


def _fecha(settings: dict) -> date | None:
    try:
        return date.fromisoformat((settings.get("event_date") or "").strip())
    except ValueError:
        return None


def _desde(settings: dict) -> datetime | None:
    try:
        return datetime.fromisoformat((settings.get("event_announced_at") or "").strip())
    except ValueError:
        return None


async def invitados(settings: dict) -> list[dict]:
    """Оплатившие текущий ивент (стадия «Гость ивента», выставленная после объявления этого ивента), без запрета писать."""
    out = []
    for g in await db.event_guests():
        eventos = await db.get_funnel_events(g["phone"])
        if memory.boleto_del_evento_actual(g, eventos, settings, _desde(settings)):
            out.append({"phone": g["phone"], "nombre": nombre_corto(g) or (g.get("whatsapp_name") or "").strip()[:20]})
    return out


async def lista_final(settings: dict) -> list[dict]:
    fecha = settings.get("event_date") or ""
    fuera = await db.phones_with_event(K_EXCLUIDO, fecha)
    return [g for g in await invitados(settings) if g["phone"] not in fuera]


async def excluir(phone: str, fecha: str) -> None:
    await db.log_event_meta(phone, K_EXCLUIDO, {"event_date": fecha})


async def confirmar(fecha: str) -> bool:
    """Аня подтвердила список. True — впервые (значение постоянное: claim_setting сравнивает значения)."""
    return await db.claim_setting(OK_KEY.format(fecha=fecha), "1")


async def _enviar(g: dict, fecha: str) -> bool:
    lead = await db.get_lead_by_phone(g["phone"]) or {}
    if lead.get("do_not_contact"):
        return False
    if g["phone"] in await db.phones_with_event(K_ENVIADA, fecha):
        return False                                     # никому повторно
    # маркер до отправки: сбой записи после отправки дал бы повтор на следующем тике (лучше не дойти, чем дважды)
    await db.log_event_meta(g["phone"], K_ENVIADA, {"event_date": fecha})
    ok = await sender.send(g["phone"], [texto(lead)])
    if not ok:
        logger.warning("опрос %s: Wazzup не принял [%s] — повтора не будет", fecha, g["phone"])
    return bool(ok)


async def run(now: datetime | None = None) -> int:
    """Шаг планировщика: список накануне, опрос на следующий день, сводка отзывов. Вернуть число отправленных опросов."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(CDMX)
    s = await db.get_settings([KEY, "event_date", "event_announced_at", DIGEST_KEY])
    enviados = 0
    fecha = _fecha(s)
    if (s.get(KEY) or "0") == "1" and fecha:
        f = fecha.isoformat()
        if local.date() == fecha - timedelta(days=1) and local.hour >= HORA_LISTA:
            clave = LISTA_KEY.format(fecha=f)
            if not (await db.get_settings([clave])).get(clave):
                gs = await invitados(s)
                if await escalation.notify_encuesta_lista(f, gs):      # не дошло — повторим на следующем тике
                    await db.set_setting(clave, "1")
                    logger.info("опрос %s: список Ане, гостей %d", f, len(gs))
        if local.date() == fecha + timedelta(days=1) and HORA_ENVIO <= local.hour < HORA_FIN_ENVIO:
            if (await db.get_settings([OK_KEY.format(fecha=f)])).get(OK_KEY.format(fecha=f)):
                for g in (await lista_final(s))[:POR_TICK * 4]:
                    if enviados >= POR_TICK:
                        break
                    try:
                        if await _enviar(g, f):
                            enviados += 1
                            await asyncio.sleep(random.uniform(*PAUSA_SEG))
                    except Exception as e:
                        logger.exception("опрос %s: не ушёл [%s]", f, g["phone"])
                        await escalation.notify_error("encuesta.enviar", repr(e), g["phone"])
            else:
                logger.info("опрос %s: Аня не подтвердила список — не шлю", f)
    if local.hour >= HORA_DIGEST:
        await resumen_diario(now, s.get(DIGEST_KEY))
    return enviados


async def resumen_diario(now: datetime, ultimo: str | None) -> int:
    """Раз в день: отзывы, о которых не было отдельного алерта."""
    try:
        desde = datetime.fromisoformat(ultimo) if ultimo else now - timedelta(days=1)
    except ValueError:
        desde = now - timedelta(days=1)
    if now - desde < timedelta(hours=20):
        return 0
    items = [{"phone": r["phone"], "nombre": nombre_corto(r) or (r.get("whatsapp_name") or ""),
              "texto": (r["meta"] or {}).get("texto")}
             for r in await db.events_since(K_RESPUESTA, desde) if not (r["meta"] or {}).get("urgente")]
    if items and not await escalation.notify_feedback_digest(items):
        return 0                                         # не дошло — повторим на следующем тике
    await db.set_setting(DIGEST_KEY, now.isoformat())
    return len(items)


async def encuesta_reciente(phone: str, now: datetime | None = None) -> bool:
    at = await db.last_event_at(phone, K_ENVIADA)
    now = now or datetime.now(timezone.utc)
    return bool(at) and now - at <= VENTANA


async def tomar_opinion(phone: str, lead: dict, text: str, now: datetime | None = None) -> bool:
    """Ответ на опрос или отзыв о прошедшем ивенте: записать и не отвечать. True — забрали сообщение."""
    if not (text or "").strip():
        return False
    from phones import canonical_phone, canonical_set
    guest = (lead or {}).get("funnel_stage") == "event_attended"
    # опрос уходит только гостям (и ручной тест — номеру разработки): остальным БД не трогаем
    puede = guest or canonical_phone(phone) in canonical_set(escalation.DEV_TEST_PHONES)
    # оплата, билет, цена — обычный путь (оплата за следующий ивент не должна уйти в вечернюю сводку, ревью 2026-11-03)
    import filters
    if filters.is_payment_claim(text) or re.search(r"\bboleto|\bpag(?:ar|o|u[eé])\b|\bcu[aá]nto\s+cuesta|\bprecio\b",
                                                  text, re.IGNORECASE):
        return False
    reciente = puede and await encuesta_reciente(phone, now)
    invitado = reciente or guest
    if not reciente and not situaciones.opinion_evento(text, invitado):
        return False
    await registrar(phone, lead, text, encuesta=reciente)
    return True


async def registrar(phone: str, lead: dict, text: str, *, encuesta: bool) -> None:
    """Отзыв к лиду: заметка (мини-CRM), маркер для сводки; вопрос, жалоба, просьба или отзыв без опроса — алерт сразу."""
    urgente = situaciones.opinion_urgente(text) or not encuesta
    fecha = datetime.now(CDMX).date().isoformat()
    await db.add_lead_note(phone, f"📝 Отзыв после ивента ({fecha}){' — ответ на опрос' if encuesta else ''}: "
                                  f"{text.strip()[:1500]}")
    await db.log_event_meta(phone, K_RESPUESTA, {"texto": text.strip()[:1500], "urgente": urgente,
                                                 "encuesta": encuesta, "fecha": fecha})
    logger.info("отзыв после ивента [%s]: записан (опрос=%s, сразу Ане=%s)", phone, encuesta, urgente)
    if urgente:
        await escalation.notify_feedback({**(lead or {}), "phone": phone}, text, encuesta=encuesta)
