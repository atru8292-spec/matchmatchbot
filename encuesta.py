"""Опрос после ивента и отзывы гостей (решения владелицы 2026-11-03). По умолчанию выключен:
app_settings post_event_survey_enabled=0; живым гостям — только после её отдельного «да».

1. Накануне ивента, с 18:00 по Мехико, — Ане в Telegram список гостей (стадия «Гость ивента» по текущему ивенту) с
   кнопками «не пришёл» и «Подтвердить список» (manager_bot: enc_no, enc_ok).
2. На следующий день после ивента, с 12:00 по Мехико, — одно сообщение (servicio.ENCUESTA_EVENTO) каждому гостю из
   подтверждённого списка; только если ключ = 1 и Аня подтвердила. Не тем, у кого запрет писать, и никому повторно.
3. Ответ гостя (7 дней после опроса) и отзыв о прошедшем ивенте — заметка к лиду (видно в мини-CRM), маркер в
   events; вопрос, жалоба или просьба — алерт Ане сразу, остальное — сводка раз в день в 19:00. Ответ на опрос явно
   хороший (всё понравилось, без «pero», жалоб и вопросов) — бот один раз благодарит её словами (GRACIAS, владелица
   2026-11-28: «если ему всё понравилось — топ, прекрасно, будем ждать тебя в след раз»); иначе не отвечает.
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
K_GRACIAS = "encuesta_gracias"                        # бот поблагодарил за хороший отзыв (один раз)
# Ответ на «всё понравилось» — её сценарий №24 «Лиду понравилось на ивенте» (зовет на звонок про агентство);
# нет в базе — запасной текст по её словам («топ, прекрасно, будем ждать тебя в след раз»), 2026-11-28.
GRACIAS_SCENARIO = 24
GRACIAS = "que padre! me da mucho gusto que te haya gustado 🤍 te esperamos en el siguiente evento"
# Явно хороший отзыв: хвалит ивент. Любое «но», жалоба, совет, вопрос или «не был» — не он (тогда бот молчит,
# отзыв в сводке или алертом, как раньше).
_BIEN_RE = re.compile(
    r"me\s+encant|me\s+gust[oó]|me\s+divert|lo\s+disfrut|disfrut[eé]|excelente|incre[ií]ble|padr[ií]simo|genial|"
    r"espectacular|maravillos|de\s+lujo|chid[oa]|10\s*/\s*10|todo\s+(?:muy\s+|s[uú]per\s+)?bien|"
    r"(?:la\s+pas[eé]|estuvo|fue|me\s+pareci[oó])\s+(?:muy\s+|s[uú]per\s+|bien\s+|re\s+)?"
    r"(?:bien|incre|padr|genial|excelente|buen|chid|bonit|divertid|lo\s+m[aá]ximo|espectacular|hermos|perfect)",
    re.IGNORECASE)
# Консервативно (ревью 2026-11-28): любое отрицание («no estuvo bien», «nada me gustó», «no asistí»), любое «но»
# без «pero» («solo que», «lo único», «ojalá»), просьба или вопрос без «?» — не благодарим, решает человек.
_PERO_RE = re.compile(
    r"\?|\b(?:no|nunca|jam[aá]s|tampoco|nada|ni|nadie)\b|\bpero\b|\baunque\b|sin\s+embargo|s[oó]lo\s+que|"
    r"lo\s+[uú]nico|eso\s+s[ií]|oj[aá]l|\bsalvo\b|excepto|detalle|demasiad|ruido|\btarde\b|lent[oa]|"
    r"mejor(?:ar|ía|ia|en)\b|\bmal[oa]?\b|aburrid|\bcar[oa]\b|\bpoc[oa]s?\b|falt[oó]|m[aá]s\s+mujeres|"
    r"muchos\s+hombres|decepci|queja|l[aá]stima|hubiera|deber[ií]an|podr[ií]an|suger|regular|\bmeh\b|"
    r"asist|alcanc|complic|"
    r"quiero|quisiera|necesito|p[aá]same|d[aá]me|m[aá]ndame|av[ií]same|\bcu[aá]l\b|cu[aá]ndo|d[oó]nde|"
    r"\bc[oó]mo\b|n[uú]mero|contacto|tel[eé]fono|whats|\bcita\b|\bpuedes\b|podr[ií]as",
    re.IGNORECASE)


def opinion_buena(text: str) -> bool:
    """Ответ на опрос явно хороший: хвалит и без «но», отрицаний, жалоб, советов, просьб и вопросов."""
    t = text or ""
    return bool(_BIEN_RE.search(t)) and not _PERO_RE.search(t) and not situaciones.contacto_chica(t)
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
              "texto": (r["meta"] or {}).get("texto"), "gracias": bool((r["meta"] or {}).get("gracias"))}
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
    # бот уже ответил на хороший отзыв и позвал на звонок (№24): дальше разговор, а не отзыв — обычный путь,
    # Аня увидит «купил билет и написал» и договорится о звонке сама
    if puede:                                            # остальным БД не трогаем (как и выше)
        gr = await db.last_event_at(phone, K_GRACIAS)
        if gr and (now or datetime.now(timezone.utc)) - gr <= VENTANA:
            return False
    reciente = puede and await encuesta_reciente(phone, now)
    invitado = reciente or guest
    if not reciente and not situaciones.opinion_evento(text, invitado):
        return False
    await registrar(phone, lead, text, encuesta=reciente)
    return True


async def _agradecer(phone: str, lead: dict, text: str, encuesta: bool, urgente: bool) -> bool:
    """Поблагодарить за хороший ответ на опрос: один раз; не в чате, который ведет человек (ручной режим или Аня уже
    сама написала ему после опроса)."""
    if not encuesta or urgente or not opinion_buena(text):
        return False
    import filters
    if filters._manual_active(lead or {}):
        return False
    now = datetime.now(timezone.utc)
    ya = await db.last_event_at(phone, K_GRACIAS)
    if ya and now - ya <= VENTANA:
        return False
    enviada = await db.last_event_at(phone, K_ENVIADA)
    if enviada and await db.manager_wrote_since(phone, enviada):
        return False                                     # чат уже ведет человек — не встреваем
    # маркер до отправки: сбой записи после отправки дал бы второе «спасибо» на следующий отзыв
    await db.log_event_meta(phone, K_GRACIAS, {"fecha": datetime.now(CDMX).date().isoformat()})
    return bool(await sender.send(phone, await texto_gracias()))


async def texto_gracias() -> list[str]:
    """Её №24 по абзацам, без «¿¡» (её стиль); нет сценария — запасной текст."""
    try:
        tmpl = (await db.get_scenario_template(GRACIAS_SCENARIO) or "").strip()
    except Exception:
        logger.exception("опрос: не прочитал сценарий №%s — запасной текст", GRACIAS_SCENARIO)
        tmpl = ""
    if not tmpl:
        return [GRACIAS]
    return [re.sub(r"[¿¡]", "", b).strip() for b in re.split(r"\n\s*\n", tmpl) if b.strip()]


async def registrar(phone: str, lead: dict, text: str, *, encuesta: bool) -> None:
    """Отзыв к лиду: заметка (мини-CRM), маркер для сводки; вопрос, жалоба, просьба или отзыв без опроса — алерт сразу.
    Явно хороший ответ на опрос — бот один раз благодарит (GRACIAS)."""
    urgente = situaciones.opinion_urgente(text) or not encuesta
    fecha = datetime.now(CDMX).date().isoformat()
    await db.add_lead_note(phone, f"📝 Отзыв после ивента ({fecha}){' — ответ на опрос' if encuesta else ''}: "
                                  f"{text.strip()[:1500]}")
    try:
        gracias = await _agradecer(phone, lead, text, encuesta, urgente)
    except Exception as e:                               # спасибо не ушло — отзыв уже записан
        logger.exception("опрос: благодарность не ушла [%s]", phone)
        await escalation.notify_error("encuesta.gracias", repr(e), phone)
        gracias = False
    try:
        await db.log_event_meta(phone, K_RESPUESTA, {"texto": text.strip()[:1500], "urgente": urgente,
                                                     "encuesta": encuesta, "fecha": fecha, "gracias": gracias})
    except Exception:
        if not gracias:
            raise
        # спасибо уже ушло: не отдаем сообщение в обычный путь (иначе второй ответ от AI), только лог
        logger.exception("опрос: маркер отзыва не записан после благодарности [%s]", phone)
    logger.info("отзыв после ивента [%s]: записан (опрос=%s, сразу Ане=%s)", phone, encuesta, urgente)
    if urgente:
        await escalation.notify_feedback({**(lead or {}), "phone": phone}, text, encuesta=encuesta)
