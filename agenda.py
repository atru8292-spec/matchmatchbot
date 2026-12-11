"""Запись лида агентства на звонок (решение владелицы 2026-10-26, отменяет решение 2026-10-24
«время звонка бот не назначает»).

Как Аня: после согласия на звонок бот сам называет конкретное время («Estas disponible martes
27 de octubre a las 10:00 AM, hora de Ciudad de México?»). Ближайший свободный час — не раньше
чем через 2 часа, в окнах Ани, Милы и Риты из мини-CRM, по Google Календарю. Запись, перенос,
проверки (прошлое, вне часов, занято, сбой Google) — только через booking.resolve_and_book;
booking.py и gcal.py не меняются.

Состояние разговора берётся из истории (последний ход бота: приглашение, наше предложение
времени, вопрос о времени) и из полей лида videocall_at / videocall_event_id (их пишет booking).
Ветка ивента сюда не заходит: шаг только для лидов агентства.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import antirepeticion
import booking
import db
import escalation
import gcal
import memory
import servicio

logger = logging.getLogger("matchmatch.agenda")

CDMX = booking.CDMX
MIN_ADELANTO = timedelta(hours=2)     # предлагаем не раньше чем через 2 часа
# записываем не ближе часа до начала: «sí» на вчерашнее предложение за 8 минут до звонка — новое время (аудит
# 2026-12-11). Час, а не два: на свежее предложение (2 ч) он отвечает в пределах часа, и это запись
MIN_RESERVA = timedelta(hours=1)
HORIZONTE = timedelta(days=14)        # дальше двух недель свободный час не ищем
MAX_CONSULTAS = 60                    # не больше 60 запросов к календарю на один поиск
MAX_OFERTAS = 2                       # после двух отказов подряд — вопрос о его времени

OFERTA = "Estás disponible {cuando}, hora de Ciudad de México?"
# Звонок перед ивентом (решение владелицы 2026-10-27): её приглашение из настоящей переписки дословно,
# время — слот в окнах Риты (лиду о Рите ни слова, всё от лица Ани).
INVITA_EVENTO = ("Seleccionamos a los invitados de nuestros eventos con mucho cuidado y nos gustaría conocerte un poco "
                 "mejor. También queremos *contarte más sobre el evento* y sobre el tipo de mujeres que asistirán ☺️")
# Между её приглашением и временем звонка — ссылка на билет (владелица 2026-11-29: «надо ссылку: тут можете
# приобрести билет и более подробную информацию, и её сообщение про отбор, и про звонок»). [event_link] подставляет
# sender из раздела «Ивент» в CRM.
# 2026-12-10 (Арина): покупка после звонка с Ритой (данные для оплаты она дает в личке), поэтому после фото ссылка —
# «все подробности», без «comprar tu boleto». На странице ивента тоже есть данные для перевода
LINK_EVENTO = "Aquí puedes ver todos los detalles del evento: [event_link]"
OFERTA_EVENTO = "estas disponible para una breve video llamada {cuando}, hora de Ciudad de México?"
# согласие вместе с вопросом или сомнением («Si, cuánto dura?»): ответ и переспрос того же времени (2026-10-27)
REOFERTA = "¿Te queda bien entonces el {cuando}, hora de Ciudad de México?"
# сомнение рядом с «sí» — не ясное согласие: время переспрашиваем, не записываем
_DUDA_RE = re.compile(r"\bpero\b|\bno\s+s[eé]\b|\btal\s+vez\b|\bcreo\b|\bquiz[aá]s?\b|\bdepende\b|\ba\s+ver\b|"
                      r"\bigual\s+y\b|\bm[aá]s\s+o\s+menos\b|"
                      # «я проверю / потом скажу» — не «да» (аудит 2026-12-11: «ok, déjame checar mi agenda y te aviso»
                      # записывал звонок)
                      r"\bd[eé]j(?:a|e)me\b|\blo\s+(?:reviso|checo|veo|pienso|consulto)\b|\bchec(?:ar|o)\b|"
                      r"\brevis(?:ar|o)\b|\bte\s+(?:aviso|digo|escribo)\b|\bluego\b|\bm[aá]s\s+tarde\b|"
                      r"\bdespu[eé]s\b|\bestoy\s+(?:manejando|trabajando|ocupad[oa]|en\s+(?:el\s+)?(?:trabajo|junta|reuni[oó]n))\b|"
                      r"\ben\s+el\s+trabajo\b|\bahorita\s+(?:no|estoy)\b|\bsi\s+puedo\b|\bno\s+puedo\b", re.IGNORECASE)
ALERTA_SIN_RITA = "звонок перед ивентом: окна Риты в мини-CRM не заданы, взяла окна Ани, проверь слот"
# Алерты Ане и Арине при подборе слота без календаря или без окон (решение 2026-10-26)
ALERTA_CALENDARIO = "календарь не прочитался, проверь слот вручную"
ALERTA_SIN_VENTANAS = "окна в мини-CRM не заданы, взяла окна Ани по умолчанию 07:00–16:00, проверь слот"
VENTANA_ANYA_DEFECTO = ("America/Mexico_City", "07:00", "16:00")
PREFERIR_LABORABLE = timedelta(hours=72)   # будни в приоритете, если будний слот не дальше 3 суток
ERROR_LEAD = booking.message_for(booking.Result(booking.Outcome.ERROR))
ALERTA_ERROR = "Google не записал, назначь время сама"
RESERVA = ("booked", "rescheduled", "same")     # исходы, после которых звонок записан


def ahora() -> datetime:
    """Текущее время в Мехико (отдельной функцией — подменяется в тестах)."""
    return datetime.now(CDMX)


# ───────────────────────── тексты ─────────────────────────

def cuando_es(dt: datetime) -> str:
    """День и время из booking.fmt_es без хвоста «(hora de CDMX)»: пояс назван в самой фразе."""
    return booking.fmt_es(dt).removesuffix(" (hora de CDMX)")


# После почты (решение владелицы 2026-10-27, как Аня в L032): данные звонка со ссылкой Meet одним сообщением;
# ссылки нет (календарь её не создаёт) — её короткое обещание, ссылку шлёт Аня.
DATOS_LLAMADA = "Te dejo los datos de la videollamada: {cuando}. Link: {link}"
LINK_LUEGO = "Listo, en un ratito te mando el link 🤍"


def datos_llamada_texto(dt: datetime, link: str) -> str:
    """«martes 27 de octubre, 9:00 AM (hora de CDMX)» и ссылка."""
    return DATOS_LLAMADA.format(cuando=booking.fmt_es(dt).replace(" a las ", ", ", 1), link=link)


async def invitar_lead(event_id: str | None, email: str | None, phone: str | None = None,
                       calendar_id: str | None = None, titulo: str | None = None) -> None:
    """Почта лида — в участники события (только когда календарь умеет Meet и приглашения). Сбой не роняет ответ."""
    if not (event_id and email and gcal.meet_enabled()):
        return
    try:
        await gcal.add_attendee(event_id, email, calendar_id, summary=titulo)
    except Exception as e:
        logger.exception("agenda [%s]: не добавила почту в участники", phone)
        await escalation.notify_error("agenda.add_attendee", repr(e), phone)


def reoferta_texto(dt: datetime) -> str:
    return REOFERTA.format(cuando=cuando_es(dt))


def consentimiento_claro(text: str) -> bool:
    """Ясное «да» на предложенное время: «sí», «va», «perfecto», «claro», «me queda bien», «ok» — без вопроса
    и без сомнения рядом (решение владелицы 2026-10-27)."""
    t = (text or "").strip()
    return bool(_SI_RE.search(t)) and "?" not in t and "¿" not in t and not _DUDA_RE.search(t)


def oferta_texto(dt: datetime, tipo: str = "agencia") -> str:
    return (OFERTA_EVENTO if tipo == "evento" else OFERTA).format(cuando=cuando_es(dt))


# ───────────────────────── ближайший свободный час ─────────────────────────

async def horarios(tipo: str = "agencia") -> tuple[dict, bool]:
    """Окна Ани, Милы и Риты из мини-CRM (как booking) и признак «окон нет вообще»: тогда окна Ани
    по умолчанию 07:00–16:00 по Мехико (решение 2026-10-26). tipo="evento" — только окна Риты, признак —
    «окна Риты не заданы» (взяты окна Ани)."""
    if tipo == "evento":
        return await booking.schedules_evento()
    try:
        raw = await db.get_settings(booking.SCHEDULE_KEYS)
    except Exception:
        logger.exception("agenda: окна не прочитались — окна Ани по умолчанию")
        raw = {}
    if not any(raw.get(k) for k in booking.SCHEDULE_KEYS):
        return {"Аня": VENTANA_ANYA_DEFECTO}, True
    return await booking._load_schedules(), False


async def proximo_slot(desde: datetime, now: datetime, excluir: datetime | None = None,
                       franja: tuple | None = None, calendario: bool = True,
                       schedules: dict | None = None, hora_min: int | None = None,
                       duracion: timedelta = booking.DURATION) -> datetime | None:
    """Ближайший целый час не раньше desde и now+2ч, который покрывает чьё-то окно и свободен в
    календаре (booking._pick_assignee — та же проверка, что при записи). Будни в приоритете: если
    ближайший слот в выходной, а будний есть не дальше 3 суток, — будний.
    excluir — час, который не предлагать (уже записанный при переносе).
    franja — (день или None, час с, час до) из «mañana en la tarde»: сначала ищем там.
    calendario=False — только по окнам (календарь не прочитался). Сбой Google пробрасывается.
    hora_min — не предлагать лиду раньше этого часа по Мехико (режим model: с 09:00)."""
    if schedules is None:
        schedules = (await horarios())[0]

    async def libre(cur: datetime) -> bool:
        if not booking._covering_names(cur, schedules):
            return False
        if not calendario:
            return True
        return await booking._pick_assignee(cur, schedules, duracion) is not None

    def candidatos():
        cur = max(desde, now + MIN_ADELANTO).astimezone(CDMX)
        if cur.minute or cur.second or cur.microsecond:
            cur = cur.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        fin = cur + HORIZONTE
        while cur < fin:
            if excluir is None or abs((cur - excluir).total_seconds()) >= 60:
                yield cur
            cur += timedelta(hours=1)

    consultas = 0
    elegido = None
    for cur in candidatos():
        if franja:
            dia, h1, h2 = franja
            if dia is not None and cur.date() != dia.date():
                continue
            if h1 is not None and not (h1 <= cur.hour < h2):
                continue
        if hora_min is not None and cur.hour < hora_min:
            continue
        if not booking._covering_names(cur, schedules):
            continue
        consultas += 1
        if consultas > MAX_CONSULTAS:
            break
        if await libre(cur):
            elegido = cur
            break
    if elegido is None and franja:
        return await proximo_slot(desde, now, excluir, None, calendario, schedules, hora_min, duracion)
    if elegido is not None and elegido.weekday() >= 5 and not franja:
        for cur in candidatos():
            if cur <= elegido:
                continue
            if cur - now > PREFERIR_LABORABLE:
                break
            if cur.weekday() < 5 and (hora_min is None or cur.hour >= hora_min) \
                    and booking._covering_names(cur, schedules):
                consultas += 1
                if consultas > MAX_CONSULTAS:
                    break
                if await libre(cur):
                    return cur
    return elegido


# ───────────────────────── время из текста лида ─────────────────────────

def _sin_acentos(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


_DIAS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6}
_MESES = {m: i + 1 for i, m in enumerate(("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
                                          "agosto", "septiembre", "octubre", "noviembre", "diciembre"))}
# Пояс, если лид сам его назвал («a las 10 hora de Colombia»). Без названия — Мехико.
_ZONAS = [
    (r"\b(?:colombia|bogota|peru|lima|ecuador|quito|panama)\b", "America/Bogota"),
    (r"\b(?:texas|houston|dallas|austin|san antonio|chicago|cst|cdt)\b", "America/Chicago"),
    (r"\b(?:nueva york|new york|miami|florida|atlanta|boston|hora del este|tiempo del este|est|edt)\b",
     "America/New_York"),
    (r"\b(?:tijuana|los angeles|california|san diego|las vegas|seattle|hora del pacifico|pst|pdt)\b",
     "America/Los_Angeles"),
    (r"\b(?:arizona|phoenix|hermosillo|sonora)\b", "America/Phoenix"),
    (r"\b(?:denver|colorado)\b", "America/Denver"),
    (r"\b(?:cancun|quintana roo)\b", "America/Cancun"),
    (r"\b(?:espana|madrid|barcelona)\b", "Europe/Madrid"),
    (r"\b(?:argentina|buenos aires)\b", "America/Argentina/Buenos_Aires"),
    (r"\b(?:chile|santiago de chile)\b", "America/Santiago"),
    (r"\b(?:venezuela|caracas)\b", "America/Caracas"),
    (r"\b(?:guatemala|costa rica|el salvador|honduras|nicaragua)\b", "America/Guatemala"),
]
_VAGO_RE = re.compile(r"\b(?:en|por|a)\s+la\s+(?:manana|tarde|noche)\b|temprano|mas\s+tarde|al\s+rato|"
                      r"otro\s+dia|proxima\s+semana|semana\s+que\s+viene|esta\s+semana|fin\s+de\s+semana|"
                      r"cuando\s+(?:sea|quieras|puedas)|cualquier|\bdespues\b|\bluego\b")
_AMPM_RE = re.compile(r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?)(?![a-z])")
_A_LAS_RE = re.compile(r"\ba\s+la(?:s)?\s+(\d{1,2})(?::(\d{2}))?(?:\s+y\s+(media|cuarto))?"
                       r"(?:\s*(?:hrs?|horas)\b)?(?:\s+(?:de|en|por)\s+la\s+(manana|tarde|noche))?")
_HHMM_RE = re.compile(r"(?<![\d/])(\d{1,2}):(\d{2})(?:\s*(?:hrs?|horas))?\b")
_HRS_RE = re.compile(r"(?<![\d/])(\d{1,2})\s*(?:hrs?|horas)\b")
_FECHA_MES_RE = re.compile(r"\b(\d{1,2})\s+de\s+(" + "|".join(_MESES) + r")\b")
_FECHA_BARRA_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})\b")
_EL_DIA_RE = re.compile(r"\bel\s+(\d{1,2})\b(?!\s*(?::|a\.?\s?m|p\.?\s?m|hrs?\b|horas))")


def _zona(t: str) -> ZoneInfo:
    for pat, tz in _ZONAS:
        if re.search(pat, t):
            return ZoneInfo(tz)
    return CDMX


def _hora(t: str) -> tuple[int, int] | None:
    """(час 0–23, минуты) из текста. Без am/pm: 1–6 — после обеда, 7–11 — утро (рабочие часы)."""
    if "mediodia" in t:
        return 12, 0
    m = _AMPM_RE.search(t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        pm = m.group(3).startswith("p")
        if not 1 <= h <= 12 or mi > 59:
            return None
        return (h % 12) + (12 if pm else 0), mi
    franja = None
    m = _A_LAS_RE.search(t)
    if m:
        h, franja = int(m.group(1)), m.group(4)
        mi = int(m.group(2) or 0) or {"media": 30, "cuarto": 15}.get(m.group(3) or "", 0)
    else:
        m = _HHMM_RE.search(t)
        if m:
            h, mi = int(m.group(1)), int(m.group(2))
        else:
            m = _HRS_RE.search(t)
            if not m:
                return None
            h, mi = int(m.group(1)), 0
    if h > 23 or mi > 59:
        return None
    if franja in ("tarde", "noche") and h < 12:
        h += 12
    elif franja == "manana":
        h = h % 12
    elif 1 <= h <= 6:
        h += 12
    return h, mi


def _dia(t: str, hoy: datetime) -> datetime | None:
    """Дата (полночь) из текста: hoy, mañana, pasado mañana, день недели, «28 de octubre», «28/10»,
    «el 28». Ближайшая в будущем; несколько — последняя упомянутая («hoy no puedo, mejor el
    miércoles» → miércoles)."""
    base = hoy.replace(hour=0, minute=0, second=0, microsecond=0)
    cand: list[tuple[int, datetime | None]] = []
    pasado = [m.start() for m in re.finditer(r"pasado\s+manana", t)]
    cand += [(p, base + timedelta(days=2)) for p in pasado]
    for m in re.finditer(r"(?<!de la )(?<!en la )(?<!por la )\bmanana\b", t):
        if not any(p <= m.start() <= p + 8 for p in pasado):
            cand.append((m.start(), base + timedelta(days=1)))
    cand += [(m.start(), base) for m in re.finditer(r"\bhoy\b", t)]
    cand += [(m.start(), _fecha(base, int(m.group(1)), _MESES[m.group(2)])) for m in _FECHA_MES_RE.finditer(t)]
    cand += [(m.start(), _fecha(base, int(m.group(1)), int(m.group(2)))) for m in _FECHA_BARRA_RE.finditer(t)]
    for nombre, wd in _DIAS.items():
        # тот же день недели, что сегодня, — сегодня (час уже прошёл — следующая неделя, в interpretar)
        cand += [(m.start(), base + timedelta(days=(wd - base.weekday()) % 7))
                 for m in re.finditer(rf"\b{nombre}\b", t)]
    if not cand:
        for m in _EL_DIA_RE.finditer(t):
            d = int(m.group(1))
            mes = base.month if d >= base.day else base.month % 12 + 1
            cand.append((m.start(), _fecha(base, d, mes)))
    cand = [c for c in cand if c[1] is not None]
    return max(cand, key=lambda c: c[0])[1] if cand else None


def _fecha(base: datetime, d: int, mes: int) -> datetime | None:
    try:
        f = base.replace(month=mes, day=d)
    except ValueError:
        return None
    if f < base:
        try:
            f = f.replace(year=f.year + 1)
        except ValueError:
            return None
    return f


_FRANJAS = (("manana", 7, 12), ("tarde", 12, 19), ("noche", 18, 23), ("mediodia", 11, 14))


def franja_de(text: str, now: datetime) -> tuple | None:
    """Неточное время лида → промежуток для поиска слота: «mañana en la tarde» — (завтра, 12, 19),
    «el viernes» — (пятница, None, None), «en la mañana» — (None, 7, 12), «a las 10» — (None, 10, 11).
    None — ничего не понятно («cualquier hora» и т. п.: ближайший слот)."""
    t = _sin_acentos(text)
    hoy = now.astimezone(CDMX)
    dia = _dia(t, hoy)
    h1 = h2 = None
    for palabra, a, b in _FRANJAS:
        if re.search(rf"(?:en|por|a)\s+la\s+{palabra}\b|\b{palabra}\b(?!\s+a\s+las)", t) and \
                not (palabra == "manana" and re.search(r"(?<!de la )(?<!en la )(?<!por la )\bmanana\b", t)
                     and not re.search(r"(?:en|por)\s+la\s+manana", t)):
            h1, h2 = a, b
            break
    hora = _hora(t)
    if hora is not None and h1 is None:
        h1, h2 = hora[0], hora[0] + 1
    if dia is None and h1 is None:
        return None
    return (dia, h1, h2)


def interpretar(text: str, now: datetime, dia_base: datetime | None = None) -> tuple[str, datetime | None]:
    """Время звонка из сообщения лида, относительно текущей даты в Мехико.
    ("exacta", dt по Мехико) — день и час; ("vaga", None) — «mañana en la tarde», «el viernes»,
    час без дня; ("nada", None) — о времени ничего. dia_base — день нашего предложения: «mejor a
    las 12» после «martes 10am» значит вторник 12."""
    t = _sin_acentos(text)
    tz = _zona(t)
    hoy = now.astimezone(tz)
    hora = _hora(t)
    dia = _dia(t, hoy)
    if dia is None and hora is not None and dia_base is not None:
        dia = dia_base.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    if dia is not None and hora is not None:
        dt = dia.replace(hour=hora[0], minute=hora[1])
        por_nombre = any(re.search(rf"\b{n}\b", t) for n in _DIAS)
        if dt <= hoy and por_nombre and dia.date() == hoy.date():
            dt += timedelta(days=7)          # «el lunes a las 10» в понедельник после 10 — следующий
        return "exacta", dt.astimezone(CDMX)
    if dia is not None or hora is not None or _VAGO_RE.search(t):
        return "vaga", None
    return "nada", None


# ───────────────────────── состояние по истории ─────────────────────────

_OFERTA_RE = re.compile(r"(?:[Ee]st[aá]s disponible (?:para una breve video llamada )?|[Tt]e queda bien entonces el )"
                        r"(.+?), hora de Ciudad de México\?")
_ALT_RE = re.compile(r"¿te queda (.+?)\? O dime otra hora")
_CUANDO_RE = re.compile(r"(\d{1,2}) de (" + "|".join(_MESES) + r") a las (\d{1,2}):(\d{2}) (AM|PM)")
_PIDE_HORA = ("a qué hora exacta te queda", "Esa fecha ya pasó", "qué hora dentro de ese rango te queda",
              "esa hora ya está ocupada, ¿me das otra hora")
_RECHAZO_RE = re.compile(r"^\W*no\b|\bno\s+(?:puedo|me\s+queda|alcanzo|voy\s+a\s+poder|estoy|podr[eé])|"
                         r"\bme\s+queda\s+(?:muy\s+)?(?:dif[ií]cil|complicad|pesad|temprano|tarde)|\bmuy\s+temprano\b|"
                         r"\bpodemos\s+(?:a\s+las|m[aá]s\s+tarde|otra|cambiar)|"
                         r"\bmejor\s+otro\s+d[ií]a|\botro\s+d[ií]a\b|\botra\s+hora\b|ese\s+d[ií]a\s+no|"
                         r"a\s+esa\s+hora\s+no|tengo\s+(?:un\s+)?(?:compromiso|junta|trabajo|cita)|"
                         r"\b(?:cambiar|mover|reagendar|reprogramar|recorrer)\b", re.IGNORECASE)
_CAMBIO_RE = re.compile(r"\botro\s+d[ií]a\b|\botra\s+hora\b|\b(?:ya\s+)?no\s+(?:voy\s+a\s+poder|podr[eé]|"
                        r"puedo\s+(?:ese|el|a\s+esa|ma[nñ]ana|hoy|ir|asistir|conectarme))|"
                        r"\b(?:cambiar|mover|reagendar|reprogramar|recorrer)\b", re.IGNORECASE)
_SI_RE = re.compile(r"^\W*(?:s[ií]+|ok|okay|okey|va|vale|dale|sale|perfecto|claro|listo|excelente|genial|"
                    r"de\s+acuerdo|me\s+queda|me\s+parece|est[aá]\s+bien|por\s+supuesto|con\s+gusto|"
                    r"ah[ií]\s+(?:estar[eé]|nos\s+vemos)|"
                    # «me late», «agéndala», «apártamela», «súper», «de una» — тоже «да» (аудит 2026-12-11)
                    r"me\s+late|ag[eé]nd(?:a|ala|alo|amela|amelo)|ap[aá]rt(?:a|ala|alo|amela|amelo)|s[uú]per|de\s+una|"
                    r"obvio|seguro)\b|^\s*👍", re.IGNORECASE)


_OTRO_DIA_RE = re.compile(r"otro\s+d[ií]a|ese\s+d[ií]a\s+no", re.IGNORECASE)


def _siguiente_dia(dt: datetime) -> datetime:
    """Начало следующего дня по Мехико («mejor otro día» — не тот же день)."""
    return dt.astimezone(CDMX).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


def _cuando_de(texto: str, now: datetime) -> datetime | None:
    """Обратно из нашего текста («martes 27 de octubre a las 10:00 AM») — дата и час по Мехико."""
    m = _CUANDO_RE.search(texto or "")
    if not m:
        return None
    d, mes, h, mi, ampm = int(m.group(1)), _MESES[m.group(2)], int(m.group(3)), int(m.group(4)), m.group(5)
    h = h % 12 + (12 if ampm == "PM" else 0)
    hoy = now.astimezone(CDMX)
    # год ближайший к сегодня: старое предложение остаётся в прошлом (не через год)
    for year in (hoy.year, hoy.year + 1, hoy.year - 1):
        try:
            f = hoy.replace(year=year, month=mes, day=d, hour=h, minute=mi, second=0, microsecond=0)
        except ValueError:
            continue
        if abs((f - hoy).days) <= 183:
            return f
    return None


def ofrecido(last_bot: str, now: datetime) -> datetime | None:
    """Время, которое бот предложил последним ходом (наше «Estas disponible…» или «¿te queda…?»
    при занятом часе)."""
    m = _OFERTA_RE.search(last_bot or "") or _ALT_RE.search(last_bot or "")
    return _cuando_de(m.group(1), now) if m else None


def pidio_hora(last_bot: str) -> bool:
    return any(p in (last_bot or "") for p in _PIDE_HORA)


def ofertas_seguidas(mem: dict) -> int:
    """Сколько наших предложений времени подряд (с конца истории, до первого другого хода бота)."""
    n = 0
    for m in reversed(mem.get("prior") or []):
        if memory.autor(m) not in ("anna_bot", "anya_manual"):
            continue
        texto = m.get("text") or ""
        if _OFERTA_RE.search(texto) or _ALT_RE.search(texto):
            n += 1
        else:
            break
    return n


# «Ok, si tengo tiempo para una llamada», «claro, cuando quieras», «cualquier hora» — согласие, даже
# длиннее шести слов (живой тест 2026-10-26: servicio.acepta_llamada такое отбрасывал).
_SI_AMPLIO_RE = re.compile(r"^\W*(?:s[ií]+|ok|okay|va|vale|dale|sale|claro|perfecto|de\s+acuerdo|me\s+parece|"
                           r"est[aá]\s+bien|con\s+gusto|por\s+supuesto|listo)\b|\btengo\s+tiempo\b|"
                           r"\bcualquier\s+(?:hora|d[ií]a|momento)\b|\bcuando\s+(?:quieras|gustes|puedas|sea)\b|"
                           r"\bme\s+(?:late|parece\s+bien)\b", re.IGNORECASE)
_LIBRE_RE = re.compile(r"\bcualquier\s+(?:hora|d[ií]a|momento)\b|\bcuando\s+(?:quieras|gustes|puedas|sea)\b",
                       re.IGNORECASE)


_NEGACION_RE = re.compile(r"\bno\s+(?:tengo|puedo|me\s+da|alcanzo|estoy|creo|quiero)|\bahor(?:it)?a\s+no\b|"
                          r"\btodav[ií]a\s+no\b|\ba[uú]n\s+no\b|\bluego\b|\bdespu[eé]s\b|\bnunca\b",
                          re.IGNORECASE)
_MENCION_LLAMADA_RE = re.compile(r"llamada|ll[aá]m|m[aá]rcame|h[aá]blame|\btiempo\b|\bhora\b|agend|platicamos|hablamos|\bmarcar|"
                                 r"cualquier\s+(?:hora|d[ií]a|momento)|cuando\s+(?:quieras|gustes|puedas|sea)",
                                 re.IGNORECASE)


def invitacion_reciente(mem: dict, last: str, n: int = 3) -> bool:
    """Бот звал на звонок в одном из последних n ответов (а не только в последнем: между приглашением
    и «sí» бот мог ответить на «¿cómo funciona?», живой тест 2026-10-26), и лид от звонка не отказался."""
    if servicio.ofrecio_llamada(last) or servicio.es_invitacion(last):
        return True
    turnos, cur, prev_bot = [], [], False
    for m in reversed(mem.get("prior") or []):
        es_bot = memory.autor(m) in ("anna_bot", "anya_manual")
        if es_bot:
            cur.append(m.get("text") or "")
        elif cur:
            turnos.append(" ".join(cur))
            cur = []
            if servicio.rechaza_llamada(m.get("text") or ""):
                return False
        if len(turnos) >= n:
            break
    if cur and len(turnos) < n:
        turnos.append(" ".join(cur))
    return any(servicio.es_invitacion(t) or servicio.ofrecio_llamada(t) for t in turnos[:n])


def acepta(text: str, ofrecida: bool, en_ultimo: bool = True) -> bool:
    """Согласие на звонок: её прежний детектор или (после приглашения) широкое «sí, tengo tiempo».
    Приглашение было не в последнем ответе бота — голое «ok» это «понял», а не согласие: нужно
    упоминание звонка или времени («Ok, si tengo tiempo para una llamada»)."""
    if not en_ultimo and not _MENCION_LLAMADA_RE.search(text or ""):
        return False
    if _NEGACION_RE.search(text or ""):
        return False          # «ahorita no tengo tiempo», «todavía no» — отказ, не согласие (ревью)
    if servicio.acepta_llamada(text, ofrecida=ofrecida):
        return True
    if not ofrecida or servicio.rechaza_llamada(text) or _RECHAZO_RE.search(text):
        return False
    if "?" in text and not servicio._TIME_Q_RE.search(text):
        return False
    return len(text.split()) <= 14 and bool(_SI_AMPLIO_RE.search(text))


def reservado(lead: dict, now: datetime) -> datetime | None:
    """Время уже записанного звонка (в будущем), если запись была."""
    at = lead.get("videocall_at")
    if not lead.get("videocall_event_id") or not isinstance(at, datetime):
        return None
    at = at if at.tzinfo else at.replace(tzinfo=CDMX)
    return at if at > now else None


# ───────────────────────── шаг ─────────────────────────

def _res(messages: list[str], **extra) -> dict:
    return {"messages": messages, **extra}


CLARO = "¡Claro! 😊"
_PARTES_ANKETA = (("is_single", "eres soltero?"), ("age", "tu edad?"), ("profession", "a que te dedicas?"))


def calificacion_pendiente(lead: dict) -> tuple[list[str], bool] | None:
    """Звонок — только после квалификации (решение владелицы 2026-10-28, живой тест …8880: «Si, hagamos la llamada»
    после ответа на цену сразу получил время). Единая проверка перед любым предложением времени и записью
    (_proponer, _reservar). Как человек: что уже известно — по «читателю анкеты» memory.calificacion (профиль, ответ
    в истории, «ya te dije», данные этого сообщения; agente кладёт его в lead["_calif"]), спрашиваем только
    недостающее; анкету уже спрашивали дважды без ответа — не спрашиваем снова, решает Аня (повтор).
    Вернуть (тексты, повтор): анкеты нет — «¡Claro! 😊» и её анкета; анкета есть, фото нет — «¡Claro! 😊» и её текст
    про фото; повтор=True — этот же вопрос был в последнем ответе бота (не повторяем). Всё есть, уже записан или
    время уже предлагали — None."""
    calif = lead.get("_calif") or {}
    agotada = bool(calif.get("pasar"))      # две попытки анкеты без ответа — снова не спрашиваем
    ultimo = calif.get("ultimo") or ""
    nuevo = bool(calif.get("nuevo"))        # ответил на часть анкеты в этом сообщении — не повтор
    falta = falta_calificacion(lead)
    if falta is None:
        return None
    if not falta:
        return [], True                     # не холост или возраст вне рамок — не анкета, а фильтр (тишина, Аня)
    datos = [k for k in falta if k != "photo"]
    if datos:
        texto = texto_anketa(datos)
        # повтор — когда всё недостающее уже спросили в прошлом ответе (2026-10-29: спросили только возраст — остальное
        # можно спросить, не повторяясь)
        repetido = agotada or (not nuevo and set(datos) <= antirepeticion.slots_preguntados(ultimo))
        return [CLARO, texto], repetido
    repetido = "photo" in antirepeticion.slots_preguntados(ultimo) or servicio.FOTOS in ultimo
    return [CLARO, servicio.FOTOS], repetido


def falta_calificacion(lead: dict) -> list[str] | None:
    """Чего не хватает до звонка (2026-10-29: модели — как знание, а не готовый текст): ключи is_single, age,
    profession (по порядку анкеты), photo; [] — не холост или возраст вне рамок (фильтр); None — звонок можно
    (всё есть, уже записан или время уже предлагали)."""
    if lead.get("videocall_event_id") or lead.get("_oferta_previa"):
        return None
    calif = lead.get("_calif") or {}
    if calif.get("no_apto"):
        return []
    tenemos = calif.get("tenemos") or {}

    def tiene(k: str) -> bool:
        if tenemos.get(k):
            return True
        if k == "photo":
            return bool(lead.get("photo_received"))
        return lead.get(k) is True if k == "is_single" else bool(lead.get(k))
    falta = [k for k, _ in _PARTES_ANKETA if not tiene(k)] + ([] if tiene("photo") else ["photo"])
    return falta or None


def texto_anketa(datos: list[str]) -> str:
    """Её анкета: всё нет — ANKETA дословно; часть — «Platicame de ti - » и её вопросы о недостающем."""
    partes = [p for k, p in _PARTES_ANKETA if k in datos]
    return servicio.ANKETA if len(partes) == len(_PARTES_ANKETA) else "Platicame de ti - " + " ".join(partes)


def _calificacion(lead: dict) -> dict | None:
    pendiente = calificacion_pendiente(lead)
    if pendiente is None:
        return None
    msgs, repetido = pendiente
    que = "фильтр" if not msgs else "анкета" if msgs[1] != servicio.FOTOS else "фото"
    if repetido:
        # только что спросили, лид снова про звонок — не повторяем: тишина, ответит Аня (agente)
        logger.info("agenda [%s]: звонок до квалификации, %s уже спрошено — не повторяю", lead.get("phone"), que)
        return _res([], agenda={"paso": "calificacion_repetida", "falta": que})
    logger.info("agenda [%s]: звонок до квалификации — %s вместо времени", lead.get("phone"), que)
    return _res(msgs, agenda={"paso": "calificacion"})


async def _proponer(lead: dict, desde: datetime, now: datetime, excluir: datetime | None = None,
                    franja: tuple | None = None, hora_min: int | None = None, tipo: str = "agencia") -> dict:
    """Предложить ближайший свободный час — всегда конкретный, не «avísame» (решение 2026-10-26).
    Google не настроен или упал — слот по окнам без календаря и алерт Ане и Арине; окон нет —
    окна Ани по умолчанию и алерт; свободного часа в две недели нет — спрашиваем его время.
    Лид ещё не прошёл анкету и фото — вместо времени её шаг квалификации (calificacion_pendiente)."""
    pendiente = _calificacion(lead)
    if pendiente is not None:
        return pendiente
    schedules, sin_ventanas = await horarios(tipo)
    alertas = [(ALERTA_SIN_RITA if tipo == "evento" else ALERTA_SIN_VENTANAS)] if sin_ventanas else []
    dur = timedelta(minutes=booking.EVENTO_MIN) if tipo == "evento" else booking.DURATION
    slot = None
    if gcal.is_configured():
        try:
            slot = await proximo_slot(desde, now, excluir, franja, True, schedules, hora_min, dur)
        except Exception:
            logger.exception("agenda [%s]: календарь не прочитался — слот по окнам", lead.get("phone"))
            alertas.append(ALERTA_CALENDARIO)
            slot = await proximo_slot(desde, now, excluir, franja, False, schedules, hora_min, dur)
    else:
        logger.warning("agenda [%s]: google не настроен — слот по окнам", lead.get("phone"))
        alertas.append(ALERTA_CALENDARIO)
        slot = await proximo_slot(desde, now, excluir, franja, False, schedules, hora_min, dur)
    extra = {"agenda_alerta": "; ".join(alertas)} if alertas else {}
    if slot is None:
        return {**(await _preguntar_hora(tipo, hora_min)), **extra}
    return _res([oferta_texto(slot, tipo)], agenda={"paso": "oferta", "when": slot.isoformat(), "tipo": tipo}, **extra)


def horas_lead(hours: str | None, hora_min: int | None) -> str | None:
    """«7am a 4pm» → «9am a 4pm» в режиме model: лиду время не раньше HORA_MIN_LEAD (прогон 2026-10-29)."""
    m = re.match(r"^(\d{1,2})(?::(\d\d))?(am|pm)\b", hours or "")
    if not m or not hora_min:
        return hours
    h = int(m.group(1)) % 12 + (12 if m.group(3) == "pm" else 0)
    if h >= hora_min:
        return hours
    return booking._fmt_hour12(hora_min, 0) + hours[m.end():]


async def _preguntar_hora(tipo: str = "agencia", hora_min: int | None = None) -> dict:
    hours = horas_lead(await booking.hours_text_now(tipo), hora_min)
    return _res([booking.message_for(booking.Result(booking.Outcome.VAGUE, hours_text=hours))],
                agenda={"paso": "pide_hora"})


async def _reservar(lead: dict, dt: datetime, now: datetime, mem: dict | None = None, tipo: str = "agencia") -> dict:
    """Записать через booking.resolve_and_book и ответить текстом исхода из booking.message_for.
    Лид ещё не прошёл анкету и фото — не записываем, её шаг квалификации (calificacion_pendiente)."""
    pendiente = _calificacion(lead)
    if pendiente is not None:
        return pendiente
    if now < dt < now + MIN_RESERVA:
        return await _proponer(lead, now, now, tipo=tipo)    # слишком близко — следующий свободный час
    res = await booking.resolve_and_book(lead, dt.isoformat(), now, tipo=tipo)
    if (mem or {}).get("modelo_agencia") and res.hours_text:
        res.hours_text = horas_lead(res.hours_text, HORA_MIN_LEAD)
    logger.info("agenda [%s]: %s → %s", lead.get("phone"), dt.isoformat(), res.outcome.value)
    # перенос: «Te paso el link actualizado…» — только когда почта есть и ссылки Meet следом нет
    msgs = [booking.message_for(res, con_link=bool(lead.get("email")) and not res.meet_link)]
    info = {"paso": res.outcome.value, "when": res.when.isoformat() if res.when else None,
            "assignee": res.assignee, "tipo": tipo}
    # «окна Риты не заданы» — один раз: если время предлагали мы, алерт уже ушёл с предложением (ревью 2026-10-27)
    ya_alerta = ofrecido(((mem or {}).get("ultimo_mensaje_anna") or ""), now) is not None
    extra_alerta = {"agenda_alerta": ALERTA_SIN_RITA} if res.sin_rita and res.outcome.value in RESERVA and not ya_alerta else {}
    if res.outcome == booking.Outcome.ERROR:
        return _res(msgs, agenda=info, agenda_error=True)
    if res.outcome in (booking.Outcome.BOOKED, booking.Outcome.RESCHEDULED, booking.Outcome.SAME):
        # её порядок: время, потом имя и почта (если почты ещё нет)
        ya_pedido = any((m.get("text") or "").strip().endswith((servicio.NOMBRE_EMAIL, servicio.NOMBRE_EMAIL_WHATSAPP))
                        for m in (mem or {}).get("prior") or [] if memory.autor(m) == "anna_bot")
        if not lead.get("email") and not ya_pedido:
            msgs.append(servicio.NOMBRE_EMAIL)
            return _res(msgs, agenda=info, funnel_stage="videocall_set", **extra_alerta)
        # почта уже есть — её шага с почтой не будет: сразу данные звонка (если есть ссылка Meet), ручной режим и
        # алерт (ревью 2026-10-27)
        if res.meet_link and res.when:
            msgs.append(datos_llamada_texto(res.when, res.meet_link))
            await invitar_lead(res.event_id, lead.get("email"), lead.get("phone"))
        elif res.outcome == booking.Outcome.BOOKED and lead.get("email"):
            msgs.append(LINK_LUEGO)         # про ссылку — один раз, в этом же ответе (почта пришла раньше записи)
        return _res(msgs, agenda=info, funnel_stage="videocall_set", llamada_lista=True,
                    llamada_datos={"nombre": lead.get("name"), "email": lead.get("email")},
                    llamada_evento=tipo == "evento", meet_link=res.meet_link, **extra_alerta)
    return _res(msgs, agenda=info)


async def paso(lead: dict, mem: dict, user_text: str, agencia: bool, llamada: str = "agencia") -> dict | None:
    """Шаг записи на звонок для ветки агентства. None — не наш случай (дальше servicio_paso и модель).
    llamada="evento" — звонок перед ивентом: окна Риты, 15 минут, её фраза предложения (решение 2026-10-27)."""
    if not agencia:
        return None
    text = (user_text or "").strip()
    if not text:
        return None
    now = ahora()
    # режим model: лиду слот не раньше 09:00 (окно Ани с 07:00 — для её звонков, решение 2026-10-26)
    hm = HORA_MIN_LEAD if mem.get("modelo_agencia") else None
    last = (mem.get("ultimo_mensaje_anna") or "").strip()
    ya = reservado(lead, now)
    oferta = ofrecido(last, now)
    rechazo = bool(_RECHAZO_RE.search(text))

    # 1. Наше предложение времени: согласие — записываем; своё время — проверяем и записываем;
    # отказ — следующий свободный час, после двух отказов подряд — его время.
    if oferta is not None and oferta <= now:
        # предложение устарело (лид ответил после этого часа): своё время — проверяем, иначе новое
        tipo, dt = interpretar(text, now)
        if tipo == "exacta":
            return await _reservar(lead, dt, now, mem, llamada)
        if rechazo or consentimiento_claro(text):
            return await _proponer(lead, now, now, excluir=ya, hora_min=hm, tipo=llamada)
        return None
    if oferta is not None:
        tipo, dt = interpretar(text, now, dia_base=oferta)
        m_r = _RECHAZO_RE.search(text)
        if m_r and m_r.end() < len(text):
            # «a las 11 me queda difícil, ¿podemos a las 7 pm?» — его время после отказа, не наше (прогон 2026-10-29)
            tipo2, dt2 = interpretar(text[m_r.end():], now, dia_base=oferta)
            if tipo2 == "exacta":
                tipo, dt = tipo2, dt2
        # «no puedo a las 10» — отказ от предложенного часа, а не запись на него
        if tipo == "exacta" and not (rechazo and abs((dt - oferta).total_seconds()) < 60):
            return await _reservar(lead, dt, now, mem, llamada)
        if rechazo:
            if ofertas_seguidas(mem) >= MAX_OFERTAS:
                return await _preguntar_hora(llamada, hm)
            dia = _dia(_sin_acentos(text), now)
            if dia is not None and dia.date() != oferta.date():
                desde = dia          # «el martes no puedo, mejor el miércoles» — с его дня
            elif _OTRO_DIA_RE.search(text):
                desde = _siguiente_dia(oferta)
            else:
                desde = oferta + timedelta(hours=1)
            return await _proponer(lead, desde, now, excluir=ya, hora_min=hm, tipo=llamada)
        if _LIBRE_RE.search(text) and not rechazo:
            return await _reservar(lead, oferta, now, mem, llamada)     # «cualquier hora» на наш час — согласие
        if tipo == "vaga":
            # «mejor mañana en la tarde» — слот в этом промежутке, а не вопрос (решение 2026-10-26)
            return await _proponer(lead, now, now, excluir=oferta, franja=franja_de(text, now), hora_min=hm, tipo=llamada)
        if consentimiento_claro(text):
            return await _reservar(lead, oferta, now, mem, llamada)
        return None

    # 2. Мы спросили его время (неточное, прошлое, вне часов, занято): ждём день и час.
    if pidio_hora(last):
        tipo, dt = interpretar(text, now)
        if tipo == "vaga" and _hora(_sin_acentos(text)) is not None and _dia(_sin_acentos(text), now) is None:
            # «a las 4pm me queda bien» после её часов — час без дня: сегодня, если ещё успеваем, иначе завтра
            tipo, dt = interpretar(text, now, dia_base=now)
            if dt is not None and dt < now + timedelta(hours=2):
                dt += timedelta(days=1)
        if tipo == "exacta":
            return await _reservar(lead, dt, now, mem, llamada)
        if tipo == "vaga" or _LIBRE_RE.search(text):
            return await _proponer(lead, now, now, franja=franja_de(text, now), hora_min=hm, tipo=llamada)
        return None

    # 3. Уже записан: перенос («mejor otro día», другое время) — через RESCHEDULED.
    if ya is not None:
        tipo, dt = interpretar(text, now)
        cambio = bool(_CAMBIO_RE.search(text))
        if tipo == "exacta" and (cambio or not _SI_RE.search(text)):
            return await _reservar(lead, dt, now, mem, llamada)
        if cambio and "?" not in text:
            desde = _siguiente_dia(ya) if _OTRO_DIA_RE.search(text) else now
            return await _proponer(lead, desde, now, excluir=ya, hora_min=hm, tipo=llamada)
        return None        # повторное «ok», имя и почта и прочее — как раньше, второй записи нет

    # Шаг «имя и почта» (её «cual es tu nombre completo y tu email?») — как раньше, servicio_paso.
    if last.endswith((servicio.NOMBRE_EMAIL, servicio.NOMBRE_EMAIL_WHATSAPP)) or last.endswith(servicio.CORREO):
        return None

    # 4. Согласие на приглашение («sí», «ok», «va», «llámame», «Ok, si tengo tiempo para una llamada»),
    # можно сразу со временем. Приглашение — в одном из последних ответов бота, не только в последнем.
    en_ultimo = servicio.ofrecio_llamada(last) or servicio.es_invitacion(last)
    ofrecida = en_ultimo or invitacion_reciente(mem, last)
    tipo, dt = interpretar(text, now)
    if ofrecida and not servicio.rechaza_llamada(text) and tipo == "exacta" and "?" not in text:
        return await _reservar(lead, dt, now, mem, llamada)
    if acepta(text, ofrecida, en_ultimo):
        # пожелание по времени — из этого сообщения или из прошлых (agente кладёт mem["texto_hora"], 2026-10-29)
        previo = mem.get("texto_hora") or ""
        franja = franja_de(text, now) if tipo == "vaga" else (
            franja_de(previo, now) if previo and interpretar(previo, now)[0] == "vaga" else None)
        return await _proponer(lead, now, now, franja=franja, hora_min=hm, tipo=llamada)
    return None


HORA_MIN_LEAD = 9           # режим model: слот лиду не раньше 09:00 по Мехико (решение 2026-10-26)

# «Сейчас не могу» (живой прогон 2026-10-26: «ahorita no tengo tiempo» → слот сегодня в 11:00):
# слот не в тот же день, а с завтрашнего.
_NO_AHORA_RE = re.compile(r"\b(?:ahorita|ahora|hoy)\s+no\b|\bno\s+tengo\s+tiempo|"
                          r"\b(?:estoy|ando)\s+(?:muy\s+)?(?:ocupad|en\s+el\s+trabajo|trabajando|manejando)|"
                          r"\bno\s+puedo\s+(?:ahorita|ahora|hoy)|\ben\s+este\s+momento\s+no\b", re.IGNORECASE)


def no_ahora(text: str | None) -> bool:
    return bool(_NO_AHORA_RE.search(text or ""))


async def slot_para_modelo(lead: dict, user_text: str = "", hora_min: int | None = None,
                           llamada: str = "agencia") -> dict:
    """Предложение времени для ответа модели, которая поняла согласие сама (метка necesita_slot) или
    написала «avísame»: тот же конкретный слот, что и шагом выше. Лид сказал «сейчас не могу» —
    ближайший час с завтрашнего дня (режим model передаёт его текст)."""
    now = ahora()
    # «mañana en la tarde», «hoy en la tarde» — слот в этом промежутке (прогон 2026-10-29: предлагали 11:00)
    franja = franja_de(user_text, now) if interpretar(user_text, now)[0] == "vaga" else None
    return await _proponer(lead, _siguiente_dia(now) if no_ahora(user_text) else now, now, franja=franja,
                           hora_min=hora_min, tipo=llamada)
