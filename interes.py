"""Текущий интерес лида по всему разговору (решение 2026-10-26, проект
docs/design_interest_routing_2026-10-26.md).

Интерес (event / agency / both) меняется по последнему ясному сигналу лида, а не ставится один
раз. Модель (gpt-4.1-mini) зовём только когда в сообщении есть слова другой ветки, оба интереса
сразу или ответ на наш вопрос «¿Qué te interesa más…?»; кодовое слово, реакции, данные, фото,
«sí» — без модели. Модель предлагает, код подтверждает: уйти из ивента можно только по словам
услуги (или ответом на наш вопрос), уйти из агентства — только по словам ивента. Лид, который
весь разговор про ивент, интерес не меняет никогда.

Здесь же факты ивента для ветки агентства: реальные дата, место, тема (метки подставлены по
настройкам ивента, как в sender) — или строка «сейчас нет ближайшего ивента», если ивент не
активен или его дата прошла; и проверка меток [что-то] в исходящем тексте ветки агентства.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import knowledge
import sender
import servicio

logger = logging.getLogger("matchmatch.interes")

VALORES = ("event", "agency", "both")
# Утверждённый вопрос (из greeting_hola_evento_4p) — задаётся один раз за разговор.
PREGUNTA_PREFERENCIA = "¿Qué te interesa más, el evento o la búsqueda personalizada?"
# Первое сообщение «el evento y también el servicio» — текст greeting_hola_evento_4p (утверждён
# владелицей; запись в базе выключена, как приветствие на «hola» не используется); фраза темы —
# из настроек ([event_theme_phrase]), а не «Halloween» навсегда (ревью).
# Не больше трёх сообщений за ход: вопрос — в одном сообщении с последним абзацем.
AMBOS_PRIMERO = [
    "¡Hola! Soy Anna, fundadora de Match Match Agency 🤍",
    "El [event_weekday] [event_date] tenemos Slavic-Latino Connect Night en [event_address]: una noche "
    # без «que viven en CDMX» (2026-11-26: ивент в Канкуне; про город девушек не говорим)
    "para conocer en persona a mujeres eslavas solteras que buscan una relación seria. "
    "[event_theme_phrase]",
    "Y si prefieres algo más personal, también puedo presentarte mujeres que seleccione especialmente "
    "para ti.\n" + PREGUNTA_PREFERENCIA,
]
# Ивент не активен или прошёл: факт для ветки агентства вместо фактов ивента.
SIN_EVENTO = "Ahora no hay un evento próximo."

# Слова услуги в широком смысле: «algo más personal», «búsqueda personalizada», «agencia».
# Явные слова услуги: не «busco una mujer» (это про пару, лид ивента так тоже пишет) и не «personal»
# вообще («buena personalidad», «entrenador personal») — ревью 2026-10-26.
_SERVICIO_RE = re.compile(r"\bservicio|\bagencia\b|\bagency\b|matchmak|algo\s+(?:m[aá]s\s+)?personal\b|"
                          r"\bpersonalizad[oa]|b[uú]squeda\s+personal|uno\s+a\s+uno|"
                          r"\bpresent(?:ar|en|as)(?:me)?\s+(?:a\s+)?(?:una\s+)?mujer", re.IGNORECASE)
_EVENTO_RE = servicio.EVENTO_RE

# Факты ивента, которые получает ветка агентства (только для чтения). Ссылки на билет нет.
EVENT_FACT_IDS = ("event_what", "event_name", "event_date_time", "event_location", "event_city",
                  "event_halloween", "event_attendees", "event_women_profile")
_PRECIO_RE = re.compile(r"cu[aá]nto\s+(?:cuesta|vale|sale|es)|precio|costo|\$", re.IGNORECASE)

ETIQUETA_RE = re.compile(r"\[[^\[\]\n]{1,40}\]")

ROUTER_SYSTEM = (
    "Eres parte de un asistente de una agencia de citas en CDMX con dos opciones: el EVENTO (una noche "
    "para conocer mujeres eslavas en persona) y la BÚSQUEDA PERSONALIZADA (agencia, servicio de "
    "matchmaking uno a uno). Lee la conversación y el último mensaje del cliente y di qué le interesa "
    "AHORA, por su último deseo claro.\n"
    "- \"event\": quiere el evento (p. ej. «me interesa el evento», «quiero ir»).\n"
    "- \"agency\": quiere la búsqueda personalizada (p. ej. «platícame del servicio», «no puedo ir en esa "
    "fecha, ¿tienen algo más personal?», pregunta el precio del servicio para él).\n"
    "- \"both\": le interesan las dos, o pregunta por la otra opción sin dejar la suya (p. ej. «¿y hay "
    "algún evento?» hablando del servicio).\n"
    "- \"unclear\": no se sabe o no cambia nada.\n"
    "Responde solo JSON: {\"interes\": \"event|agency|both|unclear\"}"
)


def evento_vigente(settings: dict, hoy: date | None = None) -> bool:
    """Ивент активен и его дата не прошла (даты нет — считаем по event_active)."""
    if (settings or {}).get("event_active") != "1":
        return False
    d = sender._iso_date((settings or {}).get("event_date") or "")
    if d is None:
        return True
    return d >= (hoy or date.fromisoformat(knowledge.today_cdmx()))


# ── Время начала ивента и дни напоминаний (аудит рассылок 2026-12-11) ──
CDMX = ZoneInfo("America/Mexico_City")
# Время в CRM — свободный текст: «8:30 PM», «20:30», «8pm», «8:30 p. m.», «20 hrs». Час, минуты, am/pm или «h/hrs».
_HORA_RE = re.compile(r"(?<!\d)(\d{1,2})(?:\s*[:.]\s*(\d{2}))?(?!\d)\s*(?:([ap])\.?\s?m\b\.?|(h|hrs?|horas)\b)?",
                      re.IGNORECASE)


def hora_inicio(settings: dict) -> time | None:
    """Час начала ивента: event_start (форма ивента в CRM), иначе event_time (/set_event). Не разобрали — None.

    Без am/pm час 1–11 считаем вечерним (ивенты вечерние: «8:30» = 20:30). Ошибка в эту сторону — отсечка позже,
    то есть как было до 2026-12-11, а не обрыв напоминаний с утра."""
    raw = ((settings or {}).get("event_start") or (settings or {}).get("event_time") or "").strip()
    for m in _HORA_RE.finditer(raw):
        h, mins, ampm, hrs = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower(), m.group(4)
        if m.group(2) is None and not ampm and not hrs:
            continue                       # одно число без минут и без am/pm — не время
        if h > 23 or mins > 59 or (ampm and not 1 <= h <= 12):
            continue
        if ampm:
            h = h % 12 + (12 if ampm == "p" else 0)
        elif 1 <= h <= 11:
            h += 12
        return time(h, mins)
    return None


def inicio_evento(settings: dict) -> datetime | None:
    """Начало ивента (дата + час, по Мехико) или None, если даты или времени нет / не разобрали."""
    d = sender._iso_date((settings or {}).get("event_date") or "")
    hora = hora_inicio(settings)
    if d is None or hora is None:
        return None
    return datetime.combine(d, hora, tzinfo=CDMX)


def evento_empezado(settings: dict, now: datetime) -> bool:
    """Ивент уже начался (по Мехико): «hoy… todavía estás a tiempo… [ссылка]» после начала не шлём.
    Даты или времени начала нет / не разобрали — False (как раньше: отсечки нет)."""
    inicio = inicio_evento(settings)
    return inicio is not None and now >= inicio


def dia_de_recordatorio(settings: dict, hoy: date) -> bool:
    """Сегодня (по Мехико) уходит напоминание об ивенте — за день (T-1) или в день ивента.

    В эти два дня напоминание — единственное проактивное сообщение аудитории ивента: догоны и «после звонка» ей
    не шлем (в один тик 10:05 лиду пришли догон, «после звонка» и T-1 с фото — одно и то же три раза)."""
    if (settings or {}).get("event_active") != "1":
        return False
    d = sender._iso_date((settings or {}).get("event_date") or "")
    return d is not None and hoy in (d - timedelta(days=1), d)


def render_evento(text: str, settings: dict) -> str | None:
    """Метки ивента ([event_date], [event_address], [event_theme_phrase]…) — реальными значениями
    по настройкам, как sender. Значения нет — None (такой факт модели не даём)."""
    out = text or ""
    for k in sorted(set(re.findall(r"\[(event_[a-z_]+)\]", out))):
        if k == "event_link":
            return None              # ссылку на билет ветка агентства не даёт
        v = sender.event_token_value(k, settings or {})
        if v is None:
            return None
        out = out.replace(f"[{k}]", v)
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    return out


def hechos_evento(by_id: dict, settings: dict, user_text: str) -> list[dict]:
    """Факты ивента для ветки агентства, метки подставлены. Ивент не активен или прошёл — одна
    запись «Ahora no hay un evento próximo.»; цена ивента — только если спросил."""
    if not evento_vigente(settings):
        return [{"id": "evento_no_vigente", "tipo": "fact", "titulo": "Evento",
                 "contenido_es": SIN_EVENTO, "solo_lectura": True}]
    ids = list(EVENT_FACT_IDS) + (["event_price"] if _PRECIO_RE.search(user_text or "") else [])
    out = []
    for rid in ids:
        rec = by_id.get(rid)
        if not rec:
            continue
        txt = render_evento(rec.get("contenido_es") or "", settings)
        if txt:
            # только текст: без «usa los tokens [event_date]» и примеров с метками
            out.append({"id": rid, "tipo": "fact", "titulo": rec.get("titulo") or rid, "contenido_es": txt,
                        "solo_lectura": True})
    tema = (settings.get("event_theme_phrase") or "").strip()
    if tema and not any(tema in r["contenido_es"] for r in out):
        out.append({"id": "event_theme_phrase", "tipo": "fact", "titulo": "Tema", "contenido_es": tema,
                    "solo_lectura": True})
    return out


def tarjeta_evento(settings: dict) -> dict:
    """Карточка ивента для ветки агентства, когда лид спросил про ивент: реальные значения (метки
    подставлены). Ивента нет или прошёл — только «нет ближайшего ивента»."""
    if not evento_vigente(settings):
        return {"hay_evento": False, "nota": SIN_EVENTO}
    # время начала может быть ещё неизвестно (Канкун 9.12, 2026-11-26): дата без часа, а не ничего
    # (раньше пустой event_start выкидывал «cuando» целиком — модель не знала даже дату)
    cuando = render_evento("[event_weekday] [event_date], [event_start]", settings) \
        or render_evento("[event_weekday] [event_date]", settings)
    card = {"hay_evento": True, "nombre": "Slavic-Latino Connect Night",
            "cuando": cuando,
            # формулировка, которую самопроверка не путает с обещанием часа звонка (живой тест 2026-11-26)
            "hora": None if (settings.get("event_start") or "").strip() else
            "todavía no la tenemos; si pregunta: «aun no tengo la hora exacta del evento»",
            "lugar": render_evento("[event_address]", settings),
            # если не может / живёт не там (ивент 9.12 в Канкуне — «в январе в CDMX», решение владелицы 2026-11-26)
            "si_no_puede_ir": (settings.get("event_next_note") or "").strip() or None,
            "tema": (settings.get("event_theme_phrase") or "").strip() or None,
            "nota": "El cliente pregunta por el evento: contesta con estos datos y las fichas del evento."}
    return {k: v for k, v in card.items() if v}


def pregunta_evento(text: str) -> bool:
    """Лид спрашивает про ивент («¿hay algún evento?», «¿cuándo es la fiesta?»)."""
    return bool(_EVENTO_RE.search(text or "")) or bool(servicio.es_codigo(text or ""))


def etiquetas(bubbles: list[str]) -> list[str]:
    return [m for b in bubbles for m in ETIQUETA_RE.findall(b or "")]


def quitar_etiquetas(bubbles: list[str]) -> list[str]:
    out = []
    for b in bubbles:
        b = re.sub(r"[ \t]{2,}", " ", ETIQUETA_RE.sub("", b or "")).strip()
        b = re.sub(r"\s+([,.;:!?])", r"\1", b)
        if b:
            out.append(b)
    return out


# ───────────────────────── интерес ─────────────────────────

def senales(text: str) -> tuple[bool, bool]:
    """(слова ивента, слова услуги) в сообщении."""
    t = text or ""
    return bool(_EVENTO_RE.search(t)), bool(_SERVICIO_RE.search(t))


# Бот спросил анкету: имя, холост, возраст, чем занимается
_PIDE_ANKETA_RE = re.compile(r"a\s+qu[eé]\s+te\s+dedicas|en\s+qu[eé]\s+trabajas|tu\s+profesi[oó]n|tu\s+(?:trabajo|ocupaci[oó]n)|"
                             r"c[oó]mo\s+te\s+llamas|tu\s+nombre|cu[aá]ntos\s+a[nñ]os|tu\s+edad|eres\s+solter",
                             re.IGNORECASE)


# явное название ветки в коротком ответе (профессия «Matchmaking» сюда не входит)
_RAMA_RE = re.compile(r"\b(?:evento|fiesta|servicio|agencia|personalizad[ao]|b[uú]squeda|ambos|los\s+dos)\b", re.IGNORECASE)


def respuesta_de_anketa(text: str, last_bot: str) -> bool:
    """Короткий ответ без вопроса на вопрос анкеты: это данные, а не выбор ветки. Рита 2026-12-02 выбрала ивент, на
    «a que te dedicas?» ответила «Matchmaking», и интерес переключился на агентство."""
    t = (text or "").strip()
    if _RAMA_RE.search(t):
        return False                      # «mejor el servicio personalizado» — выбор ветки, модель нужна (ревью)
    return bool(_PIDE_ANKETA_RE.search(last_bot or "")) and len(t.split()) <= 4 and "?" not in t and "¿" not in t


def necesita_modelo(text: str, interest: str | None, last_bot: str) -> bool:
    """Звать ли модель интереса. Кодовое слово, реакции, данные, фото, «sí» — нет."""
    t = (text or "").strip()
    if not t or servicio.es_codigo(t) or "[фото" in t:
        return False
    if PREGUNTA_PREFERENCIA in (last_bot or ""):
        return True
    if respuesta_de_anketa(t, last_bot):
        return False
    ev, srv = senales(t)
    if not interest:
        return ev and srv                 # первое сообщение: только если названы обе ветки
    if interest == "event":
        return srv
    if interest == "agency":
        return ev
    return ev or srv                      # both


def confirmado(nuevo: str, viejo: str | None, text: str, last_bot: str, vigente: bool) -> str | None:
    """Страховка кодом поверх ответа модели. None — интерес не меняем."""
    if nuevo not in VALORES or nuevo == viejo:
        return None
    if nuevo in ("event", "both") and not vigente:
        return None                       # ивента нет — в ивент не переключаем
    ev, srv = senales(text)
    respuesta = PREGUNTA_PREFERENCIA in (last_bot or "")
    if nuevo == "agency" and not (srv or respuesta):
        return None
    if nuevo == "event" and not (ev or respuesta):
        return None
    if nuevo == "both" and not (ev or srv):
        return None
    return nuevo


async def clasificar(historial: list[dict], text: str, viejo: str | None, chat, cost) -> str:
    """Один вызов модели интереса. Возврат event/agency/both/unclear; сбой — unclear."""
    user = {"interes_guardado": viejo or "ninguno",
            "conversacion": [{"de": "cliente" if m.get("lead") else "anna", "texto": (m.get("texto") or "")[:300]}
                             for m in historial[-8:]],
            "ultimo_mensaje": text}
    try:
        raw = await chat(ROUTER_MODEL, ROUTER_SYSTEM, user, cost, max_tokens=30, temperature=0.0, retries=1)
    except Exception:
        logger.exception("interes: модель интереса упала — интерес не меняю")
        return "unclear"
    v = str((raw or {}).get("interes") or "").strip().lower()
    return v if v in VALORES else "unclear"


ROUTER_MODEL = "gpt-4.1-mini"
