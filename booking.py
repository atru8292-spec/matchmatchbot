"""Автозапись видеозвонка (#53): валидация времени + расписание троих + создание события.

Полностью автоматическая логика (бот действует без Ани). Машина состояний с обработкой
всех рискованных сценариев: прошлое, час не покрыт ничьим расписанием, слот занят,
перенос («передумал»), гонка двух лидов (advisory-lock), сбой Google → фолбэк на эскалацию.

Расписание троих (Аня/Мила/Рита) — свой часовой пояс + часы «от-до» на брата, настраивается
в мини-CRM (app_settings, ключи assignee_<slug>_{tz,start,end}), без миграции схемы. Дефолт
(пока никто не настроил) — старое поведение: все трое CDMX 07:00–14:00.

Чистые хелперы (parse/fmt/message_for/_in_window/_hours_text) тестируются без сети;
resolve_and_book делает I/O (Google + БД) и ловит сбои → Outcome.ERROR.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

import db
import gcal

logger = logging.getLogger("matchmatch.booking")

CDMX = ZoneInfo("America/Mexico_City")
# звонок агентства (подбор): лиду говорим 45 минут (владелица 2026-11-26, план Риты), а в календаре окно на час —
# событие 60 минут и следующую запись не ближе часа (владелица 2026-12-02: «агентство 45, но в календаре на час
# окошко»). Перед ивентом — EVENTO_MIN
AGENCIA_MIN = 60
DURATION = timedelta(minutes=AGENCIA_MIN)
TEST_MARK = "ТЕСТ, не звонить"


DESCRIPCION = "Videollamada con Anna, MatchMatch"     # описание события — его видит лид в приглашении
# название события: ивент — «Slavic Latino Night», агентство — «MatchMatch Agency» (Арина 2026-12-02)
_SUFIJO = {True: "Slavic Latino Night", False: "MatchMatch Agency"}


def _nombre_limpio(nombre: str | None) -> str | None:
    """Имя, как лид его написал (полное, если дал): без лишних пробелов; всё строчными — с заглавных.
    Цифры, почта, слишком длинное — не имя (None)."""
    t = re.sub(r"\s+", " ", (nombre or "")).strip(" .,;:-")
    if not t or len(t) > 60 or re.search(r"[\d@/<>]", t):
        return None
    return t.title() if t == t.lower() else t


def titulo_evento(nombre: str | None, evento: bool, phone: str | None) -> str:
    """Название события как у Ани в приглашениях: «{Имя} + Slavic Latino Night» (звонок перед ивентом),
    «{Имя} + MatchMatch» (агентство); имени нет — «Videollamada + …». Тестовые номера — «ТЕСТ, не звонить — »."""
    t = f"{_nombre_limpio(nombre) or 'Videollamada'} + {_SUFIJO[bool(evento)]}"
    return f"{TEST_MARK} — {t}" if _es_prueba(phone) else t


def propiedades_privadas(phone: str | None, evento: bool, assignee: str | None) -> dict:
    """extendedProperties.private события: видит только календарь Ани, не гости. mm_assignee — кто звонит
    (по нему занятость слота, gcal.slot_taken_names), mm_tipo — evento/agencia (звонок перед ивентом — Рита)."""
    return {"mm_assignee": assignee or "", "mm_tipo": "evento" if evento else "agencia", "mm_phone": phone or ""}


def tipo_guardado(lead: dict) -> str | None:
    """Тип записанного звонка: evento или agencia (extra_data.videocall_tipo); бронь до 2026-12-02 — None. Название
    события при приглашении лида — по брони: Рита 2026-12-02 записалась на звонок ивента, интерес потом сменился
    на агентство, и с почтой событие переименовалось в «+ MatchMatch»."""
    extra = lead.get("extra_data") if isinstance(lead.get("extra_data"), dict) else {}
    return extra.get("videocall_tipo") or None


def calendario_de(lead: dict) -> str | None:
    """Календарь, где лежит событие брони (extra_data.videocall_calendar); бронь до 2026-10-28 — None."""
    extra = lead.get("extra_data") if isinstance(lead.get("extra_data"), dict) else {}
    return extra.get("videocall_calendar") or None


async def borrar_evento_de_prueba(lead: dict | None) -> str | None:
    """Сброс тестового лида (мини-CRM, scripts/reset_test_lead): событие его брони — из календаря, по id из брони и
    в календаре брони (2026-10-28). Только тестовые номера (SILENT_BYPASS_PHONES: …8880, …8289, …1866): реальных
    лидов не трогаем. Вернуть id удалённого события или None. Сбой Google — исключение (вызывающий решает)."""
    if not lead or not _es_prueba(lead.get("phone")) or not lead.get("videocall_event_id"):
        return None
    await gcal.cancel_event(lead["videocall_event_id"], calendario_de(lead))
    logger.info("сброс тестового лида %s: событие %s удалено из календаря", lead.get("phone"), lead["videocall_event_id"])
    return lead["videocall_event_id"]


def _es_prueba(phone: str | None) -> bool:
    """Тестовый номер (SILENT_BYPASS_PHONES: …8880, …8289, …1866) — событие с пометкой TEST_MARK."""
    from config import settings
    from phones import canonical_phone
    return bool(phone) and canonical_phone(phone) in settings.silent_bypass_set

_ES_DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_ES_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
              "agosto", "septiembre", "octubre", "noviembre", "diciembre")

# Расписание por defecto — hasta que se configure en el mini-CRM (mismo comportamiento que
# antes de tener las 3 agendas independientes: CDMX 07:00–14:00 para las 3).
_DEFAULT_TZ = "America/Mexico_City"
_DEFAULT_START = "07:00"
_DEFAULT_END = "14:00"

# nombre → slug de las claves en app_settings (ver mini_api.py /assignees)
_SLUGS = {"Аня": "anya", "Рита": "rita"}   # Милу убрали 2026-11-26 (владелица)
SCHEDULE_KEYS = [
    key
    for name in _SLUGS.values()
    for key in (f"assignee_{name}_tz", f"assignee_{name}_start", f"assignee_{name}_end")
]


class Outcome(str, Enum):
    BOOKED = "booked"            # создано новое событие
    RESCHEDULED = "rescheduled"  # перенесено существующее (передумал)
    SAME = "same"               # то же время уже забронировано → переподтверждаем
    VAGUE = "vague"             # время не распознано → просим конкретное
    PAST = "past"               # время в прошлом
    OUT_OF_HOURS = "out_of_hours"  # час не покрыт ничьим расписанием
    BUSY = "busy"               # слот занят (все, кто покрывает этот час, уже заняты)
    ERROR = "error"             # сбой Google / не настроено → фолбэк на Аню


@dataclass
class Result:
    outcome: Outcome
    when: datetime | None = None
    link: str | None = None        # ссылка на событие в календаре (для Ани, лиду НЕ шлём)
    alt_when: datetime | None = None
    assignee: str | None = None    # кто ведёт (Аня/Мила/Рита) — только при BOOKED/RESCHEDULED
    hours_text: str | None = None  # «7am a 2pm» реальное окно (из расписаний), для VAGUE/OUT_OF_HOURS
    sin_rita: bool = False         # звонок перед ивентом: окна Риты не заданы, взяты окна Ани
    meet_link: str | None = None   # ссылка Google Meet события (если календарь её создал)
    event_id: str | None = None    # id события Google (для участников)


# ===== расписание троих =====

def _parse_hhmm(s: str) -> tuple[int, int]:
    """'7:30' → (7, 30). Кривое значение в БД (ручной ввод) → дефолт 07:00, не падаем."""
    try:
        h, m = s.strip().split(":")
        return int(h), int(m)
    except Exception:
        return 7, 0


def _zone(tz_str: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_str)
    except Exception:
        return CDMX  # битый/пустой tz из БД → не падаем, считаем как CDMX


# Звонок перед ивентом (решение владелицы 2026-10-27): ведёт Рита, в календаре пометка «Ивент». В календаре
# 30 минут (Арина 2026-12-02, было 15); лиду бот по-прежнему говорит «unos 15 minutos» (факт в базе знаний).
EVENTO_MIN = 30
EVENTO_ASSIGNEE = "Рита"


async def schedules_evento() -> tuple[dict[str, tuple[str, str, str]], bool]:
    """Окна для звонка перед ивентом: только Рита ({'Рита': (tz, start, end)}, False). Окна Риты в мини-CRM
    не заданы — окна Ани и признак True (в алерт)."""
    try:
        s = await db.get_settings(SCHEDULE_KEYS)
    except Exception:
        logger.exception("booking: окна для ивента не прочитались — окна Ани")
        s = {}
    if any(s.get(f"assignee_rita_{k}") for k in ("tz", "start", "end")):
        return {EVENTO_ASSIGNEE: (s.get("assignee_rita_tz") or _DEFAULT_TZ, s.get("assignee_rita_start") or _DEFAULT_START,
                                  s.get("assignee_rita_end") or _DEFAULT_END)}, False
    return {"Аня": (s.get("assignee_anya_tz") or _DEFAULT_TZ, s.get("assignee_anya_start") or _DEFAULT_START,
                    s.get("assignee_anya_end") or _DEFAULT_END)}, True


async def _load_schedules() -> dict[str, tuple[str, str, str]]:
    """{'Аня': (tz, start, end), ...}. Сбой БД / незаполненное → дефолты (старое поведение)."""
    try:
        s = await db.get_settings(SCHEDULE_KEYS)
    except Exception:
        logger.exception("booking: не смог прочитать расписания, использую дефолты")
        s = {}
    out = {}
    for name, slug in _SLUGS.items():
        out[name] = (
            s.get(f"assignee_{slug}_tz") or _DEFAULT_TZ,
            s.get(f"assignee_{slug}_start") or _DEFAULT_START,
            s.get(f"assignee_{slug}_end") or _DEFAULT_END,
        )
    return out


def _in_window(dt: datetime, tz_str: str, start_hhmm: str, end_hhmm: str) -> bool:
    """dt (tz-aware, cualquier zona) cae dentro de [start, end] en SU horario local — la
    conversión usa la fecha real de dt, así que el horario de verano se resuelve solo.

    end_hhmm SÍ se puede reservar (cierre inclusivo, confirmado por la dueña 2026-09-21:
    "las 16:00 también deben poder reservar, es la última hora") — la llamada arranca a esa
    hora y corre DURATION más allá del cierre nominal, igual que ya pasa con cualquier slot
    cercano al borde (ej. 13:45 con cierre 14:00); no hay razón para tratar el borde exacto
    distinto al resto."""
    local = dt.astimezone(_zone(tz_str))
    mod = local.hour * 60 + local.minute
    sh, sm = _parse_hhmm(start_hhmm)
    eh, em = _parse_hhmm(end_hhmm)
    return sh * 60 + sm <= mod <= eh * 60 + em


def _covering_names(dt: datetime, schedules: dict[str, tuple[str, str, str]]) -> list[str]:
    """Quiénes (de las 3) tienen ese horario dentro de SU disponibilidad configurada."""
    return [name for name, (tz, s, e) in schedules.items() if _in_window(dt, tz, s, e)]


def _fmt_hour12(h: int, m: int) -> str:
    ampm = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d}{ampm}" if m else f"{h12}{ampm}"


async def hours_text_now(tipo: str = "agencia") -> str:
    """Ventana global (unión) de las 3 agendas, para el token [horario_llamada]
    (sender.py) — mostrarla PROACTIVAMENTE la primera vez que se pregunta día/hora,
    en vez de solo como corrección tras una hora fuera de rango (pedido directo de
    la dueña, 2026-09-21: evitar la vuelta de "esa hora no aplica")."""
    schedules = (await schedules_evento())[0] if tipo == "evento" else await _load_schedules()
    return _hours_text(schedules, datetime.now(CDMX))


def _hours_text(schedules: dict[str, tuple[str, str, str]], ref: datetime) -> str:
    """Ventana global (unión) para el mensaje al lead — min inicio / max fin de las 3,
    convertido a CDMX en la fecha `ref` (aproximado: no repite día si cruza medianoche,
    suficiente para el texto informativo; la validación real usa datetime completo)."""
    starts_cdmx: list[int] = []
    ends_cdmx: list[int] = []
    for tz_str, start_hhmm, end_hhmm in schedules.values():
        tz = _zone(tz_str)
        sh, sm = _parse_hhmm(start_hhmm)
        eh, em = _parse_hhmm(end_hhmm)
        local_start = ref.astimezone(tz).replace(hour=sh, minute=sm, second=0, microsecond=0)
        local_end = ref.astimezone(tz).replace(hour=eh, minute=em, second=0, microsecond=0)
        start_cdmx = local_start.astimezone(CDMX)
        end_cdmx = local_end.astimezone(CDMX)
        starts_cdmx.append(start_cdmx.hour * 60 + start_cdmx.minute)
        ends_cdmx.append(end_cdmx.hour * 60 + end_cdmx.minute)
    lo, hi = min(starts_cdmx), max(ends_cdmx)
    return f"{_fmt_hour12(lo // 60, lo % 60)} a {_fmt_hour12(hi // 60, hi % 60)}"


# ===== otros hexlpers puros =====

def parse_proposed(iso) -> datetime | None:
    """ISO-строка от AI → tz-aware datetime в CDMX. Кривая/пустая → None."""
    if not iso or not isinstance(iso, str):
        return None
    try:
        dt = datetime.fromisoformat(iso.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=CDMX) if dt.tzinfo is None else dt.astimezone(CDMX)


def validate(dt: datetime, now: datetime) -> Outcome | None:
    """Единственная быстрая синхронная проверка (без БД): время в будущем. Покрытие
    расписаниями троих проверяется отдельно (_covering_names — нужна БД)."""
    if dt <= now:
        return Outcome.PAST
    return None


def fmt_es(dt: datetime) -> str:
    """'jueves 10 de julio a las 5:00 PM (hora de CDMX)'."""
    d = dt.astimezone(CDMX)
    hour = d.strftime("%I:%M %p").lstrip("0")
    return f"{_ES_DAYS[d.weekday()]} {d.day} de {_ES_MONTHS[d.month - 1]} a las {hour} (hora de CDMX)"


def message_for(res: Result, con_link: bool = True) -> str:
    """Сообщение лиду по исходу (испанский, скупо на эмодзи, без тире). Про ссылку в подтверждении записи — ни
    слова: бот говорит о ней один раз, после почты (решение владелицы 2026-10-28). con_link=False — перенос без
    «Te paso el link actualizado…» (почты ещё нет или данные звонка со ссылкой уходят следом)."""
    hours = res.hours_text or "7am a 2pm"
    if res.outcome in (Outcome.BOOKED, Outcome.SAME):
        return f"¡Listo! Te confirmo la videollamada: {fmt_es(res.when)}."
    if res.outcome == Outcome.RESCHEDULED:
        base = f"¡Listo, lo cambié! Tu videollamada queda para {fmt_es(res.when)}."
        return f"{base} Te paso el link actualizado en un momento 🤍" if con_link else base
    if res.outcome == Outcome.VAGUE:
        return (f"¡Claro! ¿Qué día y a qué hora exacta te queda para la videollamada? "
                f"Atiendo de {hours}, hora de Ciudad de México")
    if res.outcome == Outcome.PAST:
        return "Esa fecha ya pasó, ¿me das un día y hora a futuro para la videollamada?"
    if res.outcome == Outcome.OUT_OF_HOURS:
        return (f"Atiendo videollamadas de {hours}, hora de Ciudad de México. "
                f"¿qué hora dentro de ese rango te queda?")
    if res.outcome == Outcome.BUSY:
        if res.alt_when:
            return (f"Uy, justo esa hora ya está ocupada, ¿te queda {fmt_es(res.alt_when)}? "
                    "O dime otra hora que te acomode.")
        return (f"Uy, esa hora ya está ocupada, ¿me das otra hora que te acomode? "
                f"(de {hours}, hora de CDMX)")
    # ERROR — тёплый фолбэк (main дополнительно эскалирует Ане)
    return "Déjame confirmar el horario y te escribo en un ratito 🤍"


# ===== оркестратор (I/O) =====

async def _pick_assignee(dt: datetime, schedules: dict[str, tuple[str, str, str]],
                         duration: timedelta = DURATION) -> tuple[str, str] | None:
    """Primer responsable (orden Аня→Мила→Рита) que CUBRE ese horario (según su propia
    agenda) y AÚN está libre en el calendario para ese slot exacto. None si nadie aplica."""
    covering = set(_covering_names(dt, schedules))
    if not covering:
        return None
    taken = await gcal.slot_taken_names(dt, dt + duration)
    for name, color_id in gcal.ASSIGNEES:
        if name in covering and name not in taken:
            return name, color_id
    return None


async def _find_next_free(after: datetime, now: datetime,
                          schedules: dict[str, tuple[str, str, str]],
                          duration: timedelta = DURATION) -> datetime | None:
    """Ближайший слот (hasta 10h adelante) con alguien que lo cubra y esté libre — o None.
    Шаг — не больше 30 минут: звонок 45 мин не должен давать «a las 10:45» (2026-11-26)."""
    paso = min(duration, timedelta(minutes=30))
    cur = after + paso
    for _ in range(20):
        if cur > now and await _pick_assignee(cur, schedules, duration) is not None:
            return cur
        cur += paso
    return None


async def resolve_and_book(lead: dict, proposed_iso, now: datetime, tipo: str = "agencia") -> Result:
    """Полный цикл автозаписи. Никогда не бросает — сбой → Outcome.ERROR (фолбэк).
    tipo="evento" — звонок перед ивентом: EVENTO_MIN минут, окна Риты (не заданы — Ани), в названии «Ивент» и имя."""
    evento = tipo == "evento"
    sin_rita = False
    if evento:
        schedules, sin_rita = await schedules_evento()
    dt = parse_proposed(proposed_iso)
    if dt is None:
        schedules = schedules if evento else await _load_schedules()
        return Result(Outcome.VAGUE, hours_text=_hours_text(schedules, now), sin_rita=sin_rita)
    bad = validate(dt, now)
    if bad:
        return Result(bad)

    if not evento:
        schedules = await _load_schedules()
    duration = timedelta(minutes=EVENTO_MIN) if evento else DURATION
    if not _covering_names(dt, schedules):
        return Result(Outcome.OUT_OF_HOURS, hours_text=_hours_text(schedules, now), sin_rita=sin_rita)

    if not gcal.is_configured():
        logger.warning("booking: google не настроен → ERROR (фолбэк)")
        return Result(Outcome.ERROR)

    try:
        pool = db._get_pool()
        # один замок на день (по Мехико): звонки 45 мин пересекают соседние получасы, замок по получасу
        # не сериализовал бы 10:00 и 10:30; броней в день единицы — общий замок дня ничего не тормозит
        slot_key = dt.astimezone(CDMX).date().toordinal()
        async with pool.acquire() as conn:
            async with conn.transaction():
                # advisory-lock по слоту: сериализует одновременные брони на одно время (гонка)
                await conn.execute("SELECT pg_advisory_xact_lock($1)", slot_key)

                existing_id = lead.get("videocall_event_id")
                existing_at = lead.get("videocall_at")
                # идемпотентность: лид назвал ровно то же время, что уже забронировано
                if existing_id and existing_at and abs((existing_at - dt).total_seconds()) < 60:
                    return Result(Outcome.SAME, when=dt, link=lead.get("calendar_link"))

                assignee = await _pick_assignee(dt, schedules, duration)
                if assignee is None:
                    alt = await _find_next_free(dt, now, schedules, duration)
                    return Result(Outcome.BUSY, alt_when=alt,
                                 hours_text=_hours_text(schedules, now), sin_rita=sin_rita)
                assignee_name, color_id = assignee

                # лид видит название и описание в письме-приглашении: как у Ани, без внутреннего (2026-10-28);
                # кто звонит, ветка и телефон — в приватных свойствах события (гости их не видят) и в алерте
                summary = titulo_evento(lead.get("name"), evento, lead.get("phone"))
                privado = propiedades_privadas(lead.get("phone"), evento, assignee_name)
                minutos = int(duration.total_seconds() // 60)
                if existing_id:  # передумал → переносим существующее (без дубля)
                    ev = await gcal.patch_event(existing_id, dt, summary=summary, color_id=color_id,
                                                minutes=minutos, calendar_id=calendario_de(lead), private=privado)
                    outcome = Outcome.RESCHEDULED
                else:
                    ev = await gcal.create_event(summary, dt, description=DESCRIPCION, color_id=color_id,
                                                 minutes=minutos, private=privado)
                    outcome = Outcome.BOOKED

                link = ev.get("html_link") or ""  # ссылка на событие в календаре (для Ани)
                meet = ev.get("meet_link")        # Google Meet (только с google_meet_enabled)
                await db.set_videocall_booking(lead["phone"], dt, ev["event_id"], link,
                                               assignee=assignee_name, conn=conn, meet=meet,
                                               calendar=ev.get("calendar_id"), tipo="evento" if evento else "agencia")
                res = Result(outcome, when=dt, link=link, assignee=assignee_name, sin_rita=sin_rita, meet_link=meet,
                             event_id=ev["event_id"])
    except Exception:
        logger.exception("resolve_and_book упал → ERROR (фолбэк на Аню)")
        return Result(Outcome.ERROR)
    # записал на звонок → человек в «Лидах» (сделка в работе), уже после транзакции брони: у сделки
    # внешний ключ на строку лида, которую держит транзакция (2026-12-02: «через бота все автоматом»)
    if outcome == Outcome.BOOKED:
        import deals
        await deals.record_result_safe(lead["phone"], result="open", lead=lead,
                                       product="event" if evento else "agency", owner=assignee_name,
                                       by="Бот", source="bot")
    return res
