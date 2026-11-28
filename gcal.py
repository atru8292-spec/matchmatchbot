"""Google Calendar (автозапись видеозвонков #53) + Sheets (гостевой список) через сервис-аккаунт.

Один credentials-объект на оба API (scopes calendar + spreadsheets). googleapiclient
синхронный → публичные функции async и уходят в asyncio.to_thread (не блокируем loop).
Клиенты инициализируются лениво (первый вызов) — импорт модуля не требует настройки.

Календарь: с токеном Ани (google_oauth, 2026-10-28) create_event идёт от её имени с conferenceData → настоящая
ссылка Google Meet и лид в гостях; без токена — сервисный аккаунт, без ссылки. Таймзона
America/Mexico_City. Sheets: append_guest_row + авто-создание листа/заголовков.

Любой сбой пробрасывается — вызывающий (booking/main) ловит и уходит в фолбэк (эскалация Ане).
"""
from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta

from config import settings

logger = logging.getLogger("matchmatch.gcal")

_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/spreadsheets",
]
MEET_TZ = "America/Mexico_City"
DURATION_MIN = 45  # по умолчанию — звонок агентства (2026-11-26); бронь всегда передаёт minutes явно

# Гостевой список: лист + заголовки (создаются при первом append, если таблица пустая).
GUEST_SHEET = "Invitados"
GUEST_HEADERS = ["Nombre", "Teléfono", "Estado de pago", "Interés", "Fecha de registro"]

# Анкеты лидов (анкета-в-чате). Гибкая схема: базовые колонки + «Extra (JSON)» под будущие
# поля анкеты, которых мы пока не знаем — новые поля не потребуют менять структуру таблицы.
ANKETA_SHEET = "Solicitudes"
ANKETA_HEADERS = ["Полное имя", "Email", "Телефон", "Дата рождения", "Город",
                  "Страна происхождения", "LinkedIn/Бизнес", "Желаемый возраст партнёрши",
                  "Интерес", "Доп. данные (JSON)", "Дата регистрации"]

_calendar = None
_sheets = None
# Календарь от имени Ани (OAuth, 2026-10-28): Meet и гости. None — ещё не строили; _owner_broken — токен не
# работает (отозван/invalid_grant) до нового входа или рестарта.
_owner = None
_owner_broken = False
_owner_gen = 0                      # поколение токена: сбой старого запроса не ломает только что сохранённый новый
_owner_lock = threading.Lock()      # клиент googleapiclient/httplib2 не потокобезопасен — запросы Ани по одному


def is_configured() -> bool:
    """Готова ли интеграция (есть id календаря/таблицы и путь к ключу)."""
    return bool(settings.google_service_account_file
                and (settings.google_calendar_id or settings.google_sheet_id))


def _ensure_clients() -> None:
    """Лениво построить клиентов Calendar/Sheets из сервис-аккаунта (один раз на процесс)."""
    global _calendar, _sheets
    if _calendar is not None:
        return
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    creds = service_account.Credentials.from_service_account_file(
        settings.google_service_account_file, scopes=_SCOPES)
    _calendar = build("calendar", "v3", credentials=creds, cache_discovery=False)
    _sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)


# ===== Calendar =====

# Reparto de llamadas: hasta 3 en paralelo por slot, mismo calendario compartido — se
# distinguen por color y por el nombre en el título. Orden de prioridad fijo (2026-08-14,
# pedido directo de la dueña): Аня primero, luego Мила, luego Рита. colorId de Google:
# 3=Grape(morado), 5=Banana(amarillo), 10=Basil(verde).
# Мила больше не ведёт звонки (владелица 2026-11-26): бот распределяет Аня → Рита
ASSIGNEES: tuple[tuple[str, str], ...] = (("Аня", "3"), ("Рита", "10"))

# Mismos colores, en hex, para el mini-CRM (Google Calendar colorId → hex de su paleta oficial).
COLOR_HEX: dict[str, str] = {"3": "#8E24AA", "5": "#F6BF26", "10": "#0B8043"}


async def is_slot_free(start: datetime, end: datetime) -> bool:
    """Свободен ли слот [start, end) в календаре (freebusy). tz-aware datetime."""
    return await asyncio.to_thread(_is_slot_free_sync, start, end)


def _is_slot_free_sync(start: datetime, end: datetime) -> bool:
    _ensure_clients()
    body = {"timeMin": start.isoformat(), "timeMax": end.isoformat(),
            "items": [{"id": settings.google_calendar_id}]}
    resp = _calendar.freebusy().query(body=body).execute()
    busy = resp.get("calendars", {}).get(settings.google_calendar_id, {}).get("busy", [])
    return len(busy) == 0


async def slot_taken_names(start: datetime, end: datetime) -> set[str]:
    """Qué nombres de ASSIGNEES ya tienen un evento (no cancelado) en el slot [start, end).

    Identifica por extendedProperties.private.mm_assignee (2026-10-28: el título lo ve el lead en la invitación,
    ya no lleva «[Nombre]»); eventos anteriores — por el tag «[Nombre]» en el título. Necesario porque con agendas
    propias por persona el ORDEN de creación ya no coincide con la prioridad (p.ej. el primer booking del slot
    puede tocarle a Мила si Аня no cubre esa hora), así que no basta con contar eventos."""
    return await asyncio.to_thread(_slot_taken_names_sync, start, end)


def _slot_taken_names_sync(start: datetime, end: datetime) -> set[str]:
    _ensure_clients()
    resp = _calendar.events().list(
        calendarId=settings.google_calendar_id,
        timeMin=start.isoformat(), timeMax=end.isoformat(),
        singleEvents=True, showDeleted=False,
    ).execute()
    taken: set[str] = set()
    for ev in resp.get("items", []):
        if ev.get("status") == "cancelled":
            continue
        quien = ((ev.get("extendedProperties") or {}).get("private") or {}).get("mm_assignee")
        summary = ev.get("summary") or ""
        for name, _color in ASSIGNEES:
            if quien == name or f"[{name}]" in summary:
                taken.add(name)
    return taken


def reset_owner() -> None:
    """Сбросить клиента Ани (после нового входа — токен сразу в работу)."""
    global _owner, _owner_broken, _owner_gen
    _owner, _owner_broken = None, False
    _owner_gen += 1


def _owner_calendar() -> tuple:
    """(клиент Calendar от имени Ани, поколение, причина-сбоя). Клиента нет — None: нет токена, токен уже не
    работает или файлы не читаются (тогда причина — для алерта)."""
    global _owner, _owner_broken
    gen = _owner_gen
    if _owner_broken:
        return None, gen, None
    if _owner is None:
        import google_oauth
        try:
            creds = google_oauth.load_credentials()
            if creds is None:
                return None, gen, None
            from googleapiclient.discovery import build
            _owner = build("calendar", "v3", credentials=creds, cache_discovery=False)
        except Exception as e:
            logger.exception("gcal: токен или клиент OAuth Ани не читается")
            return None, gen, _mark_broken(e, gen)
    return _owner, gen, None


# Ответы Google про сам токен: отозван, клиент удалён — нужен новый вход. Прочее (503, таймаут) — разовый сбой.
_DEAD_TOKEN = ("invalid_grant", "invalid_client", "unauthorized_client", "deleted_client")


def _auth_failed(e: Exception) -> bool:
    """Ошибка значит «токен Ани не работает» (отозван, invalid_grant, 401) — не разовый сбой Google."""
    from google.auth.exceptions import RefreshError
    if isinstance(e, RefreshError):
        if getattr(e, "retryable", False):
            return False
        text = str(e)
        return any(code in text for code in _DEAD_TOKEN) or "temporarily" not in text
    return getattr(getattr(e, "resp", None), "status", None) == 401


def _mark_broken(e: Exception, gen: int) -> str | None:
    """Токен Ани не работает: дальше — сервисный аккаунт. Вернуть причину для алерта (без секретов).
    Пока шёл запрос, Аня вошла заново (поколение сменилось) — свежий токен не трогаем, алерта нет."""
    global _owner, _owner_broken
    if gen != _owner_gen:
        return None
    _owner, _owner_broken = None, True
    logger.error("gcal: токен Ани не работает (%s) — сервисный аккаунт без Meet", type(e).__name__)
    return type(e).__name__


def _as_owner(fn):
    """Выполнить fn(клиент Ани) под замком. Вернуть (результат, причина-сбоя-токена). Клиента нет или токен
    не работает — (None, причина|None); прочие ошибки пробрасываются."""
    with _owner_lock:
        owner, gen, failed = _owner_calendar()
        if owner is None:
            return None, failed
        try:
            return fn(owner), None
        except Exception as e:
            if _auth_failed(e):
                return None, _mark_broken(e, gen) or "-"
            raise


async def _after(res: dict) -> dict:
    """Токен слетел во время запроса — алерт владелице (раз в сутки)."""
    reason = res.pop("_auth_failed", None)
    if reason and reason != "-":
        import google_oauth
        await google_oauth.alert_access_lost(reason)
    return res


def meet_enabled() -> bool:
    """Создавать ли ссылку Meet и звать лида в гости: флаг google_meet_enabled и рабочий токен Ани (OAuth)."""
    if not settings.google_meet_enabled or _owner_broken:
        return False
    import google_oauth
    return google_oauth.has_token()


async def create_event(summary: str, start: datetime, description: str = "",
                       color_id: str | None = None, minutes: int = DURATION_MIN,
                       private: dict | None = None) -> dict:
    """Создать событие. color_id — цвет события (см. ASSIGNEES); minutes — длительность (звонок перед ивентом —
    15). С meet_enabled() — от имени Ани со ссылкой Google Meet (conferenceData hangoutsMeet); токен не работает
    или Google отказал — через сервисный аккаунт без ссылки (ссылку шлёт Аня вручную). Вернуть
    {event_id, html_link, meet_link, calendar_id}. private — extendedProperties.private (гости не видят)."""
    return await _after(await asyncio.to_thread(_create_event_sync, summary, start, description, color_id, minutes,
                                                private))


def _create_event_sync(summary: str, start: datetime, description: str,
                       color_id: str | None, minutes: int = DURATION_MIN, private: dict | None = None) -> dict:
    _ensure_clients()
    end = start + timedelta(minutes=minutes)
    body = {
        "summary": summary,
        "description": description,
        "start": {"dateTime": start.isoformat(), "timeZone": MEET_TZ},
        "end": {"dateTime": end.isoformat(), "timeZone": MEET_TZ},
    }
    if color_id:
        body["colorId"] = color_id
    if private:
        body["extendedProperties"] = {"private": private}
    failed = None
    if meet_enabled():
        import uuid
        meet_body = {**body, "conferenceData": {"createRequest": {
            "requestId": uuid.uuid4().hex, "conferenceSolutionKey": {"type": "hangoutsMeet"}}}}

        def insert(owner):
            return owner.events().insert(calendarId=settings.google_calendar_id, body=meet_body,
                                         conferenceDataVersion=1, sendUpdates="all").execute()
        try:
            ev, failed = _as_owner(insert)
        except Exception:
            logger.exception("gcal: Meet не создался — событие без ссылки")
            ev = None
        if ev is not None:
            # событие у Ани уже есть — дальше никаких откатов на сервисный аккаунт (иначе дубль на слот)
            meet = ev.get("hangoutLink")
            if not meet:      # Meet ещё создаётся — перечитать один раз
                try:
                    again, _ = _as_owner(lambda o: o.events().get(
                        calendarId=settings.google_calendar_id, eventId=ev["id"]).execute())
                    meet = (again or {}).get("hangoutLink")
                except Exception:
                    logger.exception("gcal: не перечитала событие %s за ссылкой Meet", ev["id"])
            return {"event_id": ev["id"], "html_link": ev.get("htmlLink"), "meet_link": meet,
                    "calendar_id": settings.google_calendar_id}
    ev = _calendar.events().insert(calendarId=settings.google_calendar_id, body=body).execute()
    res = {"event_id": ev["id"], "html_link": ev.get("htmlLink"), "meet_link": None,
           "calendar_id": settings.google_calendar_id}
    if failed:
        res["_auth_failed"] = failed
    return res


def _candidates(calendar_id: str | None) -> list[str]:
    """Где искать событие брони: сохранённый календарь; бронь без него (до 2026-10-28) — текущий, потом прежние."""
    if calendar_id:
        return [calendar_id]
    old = [c.strip() for c in (settings.google_calendar_old_ids or "").split(",") if c.strip()]
    return [settings.google_calendar_id] + [c for c in old if c != settings.google_calendar_id]


def _not_found(e: Exception) -> bool:
    return getattr(getattr(e, "resp", None), "status", None) in (404, 410)


def _locate_sync(event_id: str, calendar_id: str | None) -> tuple[str | None, dict | None]:
    """(календарь, событие) — первый из _candidates, где событие есть (сервисным аккаунтом). Нигде — (None, None).
    Сохранённый календарь не проверяется лишним запросом. Сбой не «нет события» — исключение."""
    if calendar_id:
        return calendar_id, None
    _ensure_clients()
    for cal in _candidates(None):
        try:
            return cal, _calendar.events().get(calendarId=cal, eventId=event_id).execute()
        except Exception as e:
            if not _not_found(e):
                raise
    return None, None


async def add_attendee(event_id: str, email: str, calendar_id: str | None = None,
                       summary: str | None = None) -> bool:
    """Почту лида — в гости события от имени Ани (приглашение на почту шлёт Google, sendUpdates=all).
    Сервисный аккаунт гостей звать не может: без рабочего токена или событие в прежнем календаре — False.
    summary — новое название тем же запросом (полное имя лида пришло с почтой — оно и будет в приглашении).
    Прочий сбой — исключение."""
    return (await _after(await asyncio.to_thread(_add_attendee_sync, event_id, email, calendar_id, summary)))["ok"]


def _add_attendee_sync(event_id: str, email: str, calendar_id: str | None = None,
                       summary: str | None = None) -> dict:
    if (calendar_id or settings.google_calendar_id) != settings.google_calendar_id:
        return {"ok": False}

    def add(owner):
        ev = owner.events().get(calendarId=settings.google_calendar_id, eventId=event_id).execute()
        attendees = [a for a in ev.get("attendees") or [] if a.get("email") != email] + [{"email": email}]
        body = {"attendees": attendees, **({"summary": summary} if summary else {})}
        owner.events().patch(calendarId=settings.google_calendar_id, eventId=event_id,
                             body=body, sendUpdates="all").execute()
        return True
    ok, failed = _as_owner(add)
    res = {"ok": bool(ok)}
    if failed:
        res["_auth_failed"] = failed
    return res


def get_event_sync(event_id: str, calendar_id: str | None = None) -> dict | None:
    """Событие брони (status, start…) — в календаре брони или прежних; нет нигде — None. Сбой — исключение
    (calsync: сверка CRM с календарем, 2026-11-28)."""
    _ensure_clients()
    for cal in _candidates(calendar_id):
        try:
            return _calendar.events().get(calendarId=cal, eventId=event_id).execute()
        except Exception as e:
            if _not_found(e):
                continue
            raise
    return None


async def event_active(event_id: str, calendar_id: str | None = None) -> bool:
    """Событие есть и не отменено (для напоминания в день звонка) — в календаре брони; бронь без сохранённого
    календаря — в текущем или прежнем (смена календаря не делает старую бронь «удалённой»). Сбой — исключение."""
    return await asyncio.to_thread(_event_active_sync, event_id, calendar_id)


def _event_active_sync(event_id: str, calendar_id: str | None = None) -> bool:
    _ensure_clients()
    for cal in _candidates(calendar_id):
        try:
            ev = _calendar.events().get(calendarId=cal, eventId=event_id).execute()
        except Exception as e:
            if _not_found(e):
                continue
            raise
        return ev.get("status") != "cancelled"
    return False


async def patch_event(event_id: str, start: datetime, summary: str | None = None,
                      color_id: str | None = None, minutes: int = DURATION_MIN,
                      calendar_id: str | None = None, private: dict | None = None) -> dict:
    """Перенести существующее событие на новое время (кейс «передумал») в календаре брони. Опционально
    обновить title/color (реассайн ответственного при переносе на другой слот). Вернуть ссылки и календарь."""
    return await _after(await asyncio.to_thread(_patch_event_sync, event_id, start, summary, color_id, minutes,
                                                calendar_id, private))


def _patch_event_sync(event_id: str, start: datetime, summary: str | None,
                      color_id: str | None, minutes: int = DURATION_MIN,
                      calendar_id: str | None = None, private: dict | None = None) -> dict:
    _ensure_clients()
    end = start + timedelta(minutes=minutes)
    body = {"start": {"dateTime": start.isoformat(), "timeZone": MEET_TZ},
            "end": {"dateTime": end.isoformat(), "timeZone": MEET_TZ}}
    if summary:
        body["summary"] = summary
    if color_id:
        body["colorId"] = color_id
    if private:
        body["extendedProperties"] = {"private": private}
    cal = _locate_sync(event_id, calendar_id)[0] or settings.google_calendar_id
    failed = None
    if cal == settings.google_calendar_id and meet_enabled():   # от имени Ани — гости получат письмо
        ev, failed = _as_owner(lambda o: o.events().patch(
            calendarId=cal, eventId=event_id, body=body, sendUpdates="all").execute())
        if ev is not None:
            return {"event_id": ev["id"], "html_link": ev.get("htmlLink"), "meet_link": ev.get("hangoutLink"),
                    "calendar_id": cal}
    ev = _calendar.events().patch(calendarId=cal, eventId=event_id, body=body).execute()
    res = {"event_id": ev["id"], "html_link": ev.get("htmlLink"), "meet_link": ev.get("hangoutLink"),
           "calendar_id": cal}
    if failed:
        res["_auth_failed"] = failed
    return res


async def cancel_event(event_id: str, calendar_id: str | None = None) -> None:
    """Удалить событие (при отмене) в календаре брони. Тихо игнорирует, если уже нет."""
    await _after(await asyncio.to_thread(_cancel_event_sync, event_id, calendar_id))


def _cancel_event_sync(event_id: str, calendar_id: str | None = None) -> dict:
    _ensure_clients()
    res: dict = {}
    try:
        cal = _locate_sync(event_id, calendar_id)[0]
    except Exception:
        logger.warning("cancel_event: не нашла календарь события %s", event_id)
        return res
    if cal is None:
        logger.warning("cancel_event: события %s нет (возможно уже удалено)", event_id)
        return res
    if cal == settings.google_calendar_id and meet_enabled():   # от имени Ани — гости получат письмо об отмене
        try:
            done, failed = _as_owner(lambda o: o.events().delete(
                calendarId=cal, eventId=event_id, sendUpdates="all").execute() or True)
            if done:
                return res
            if failed:
                res["_auth_failed"] = failed
        except Exception:
            logger.warning("cancel_event: от имени Ани не удалилось %s — пробую сервисным аккаунтом", event_id)
    try:
        _calendar.events().delete(calendarId=cal, eventId=event_id).execute()
    except Exception:
        logger.warning("cancel_event: не удалось удалить %s (возможно уже нет)", event_id)
    return res


# ===== Sheets (гостевой список) =====

async def append_guest_row(name: str, phone: str, status: str, interest: str,
                           registered: str) -> None:
    """Добавить строку гостя в лист Invitados (создаёт лист/заголовки, если пусто)."""
    await asyncio.to_thread(_append_guest_row_sync, [name, phone, status, interest, registered])


def _col_letter(n: int) -> str:
    """Номер колонки (1-based) → буква (1→A … 26→Z, 27→AA). Хватает на любую схему."""
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _ensure_sheet_sync(title: str, headers: list) -> None:
    """Создать лист + строку заголовков, если листа/заголовков ещё нет. Идемпотентно."""
    ss = _sheets.spreadsheets()
    meta = ss.get(spreadsheetId=settings.google_sheet_id).execute()
    if title not in [s["properties"]["title"] for s in meta.get("sheets", [])]:
        ss.batchUpdate(spreadsheetId=settings.google_sheet_id, body={
            "requests": [{"addSheet": {"properties": {"title": title}}}]}).execute()
    rng = f"{title}!A1:{_col_letter(len(headers))}1"
    if not ss.values().get(spreadsheetId=settings.google_sheet_id, range=rng).execute().get("values"):
        ss.values().update(spreadsheetId=settings.google_sheet_id, range=rng,
                           valueInputOption="RAW", body={"values": [headers]}).execute()


def _append_row_sync(title: str, headers: list, row: list) -> None:
    _ensure_clients()
    _ensure_sheet_sync(title, headers)
    last = _col_letter(len(headers))
    _sheets.spreadsheets().values().append(
        spreadsheetId=settings.google_sheet_id, range=f"{title}!A:{last}",
        valueInputOption="RAW", insertDataOption="INSERT_ROWS",
        body={"values": [row]}).execute()


def _append_guest_row_sync(row: list) -> None:
    _append_row_sync(GUEST_SHEET, GUEST_HEADERS, row)


async def append_anketa_row(name: str, email: str, phone: str, dob: str, city: str,
                            country: str, business: str, desired_age: str, interest: str,
                            extra_json: str, registered: str) -> None:
    """Добавить строку анкеты лида в лист Solicitudes (создаёт лист/заголовки, если пусто).

    Гибкая схема: базовые колонки + Extra(JSON) под будущие поля (не ломает структуру)."""
    await asyncio.to_thread(_append_row_sync, ANKETA_SHEET, ANKETA_HEADERS,
                            [name, email, phone, dob, city, country, business, desired_age,
                             interest, extra_json, registered])


# ===== Гостевой список ивента (БОЕВАЯ книга Ани, google_guest_sheet_id) =====
# Пишем в СУЩЕСТВУЮЩУЮ вкладку конкретного ивента (агентство создаёт её сама). Макет между
# вкладками разный (муж-блок то в C, то в A) → колонки ищем ПО ЗАГОЛОВКУ, а не по букве.
# Заполняем только мужской блок: Men/Emails/Number/Age/Profession. Pago/Photos/Notes и весь
# женский блок НЕ трогаем. Вкладку не создаём (если её нет — вызывающий алертит Ане).

# Какое поле гостя → в какой заголовок писать (нормализованные варианты имени заголовка).
GUEST_FIELD_HEADERS = {
    "men": ("men",), "emails": ("emails", "email"), "number": ("number",),
    "age": ("age",), "profession": ("profession",),
}


def _norm_hdr(v) -> str:
    return str(v).strip().lower() if v is not None else ""


def _find_event_tab(ss, sid: str, tab_name: str):
    """Точное title вкладки, совпавшей по strip (у вкладок бывают хвостовые пробелы), или None."""
    meta = ss.get(spreadsheetId=sid).execute()
    want = (tab_name or "").strip()
    for s in meta.get("sheets", []):
        if s["properties"]["title"].strip() == want:
            return s["properties"]["title"]
    return None


def _guest_columns(header_row: list) -> dict | None:
    """По строке-заголовку → {field: col_index0} для МУЖСКОГО блока.

    Границу справа ставим по колонке Women (второй Number/Emails — женские, их не берём).
    None если не нашли обязательный заголовок Men."""
    cells = [_norm_hdr(c) for c in header_row]
    if "men" not in cells:
        return None
    men_i = cells.index("men")
    bound = len(cells)  # правая граница муж-блока — первая "women" после Men
    for j in range(men_i + 1, len(cells)):
        if cells[j] == "women":
            bound = j
            break
    cols = {}
    for field, names in GUEST_FIELD_HEADERS.items():
        for j in range(men_i, bound):
            if cells[j] in names:
                cols[field] = j
                break
    return cols if "men" in cols else None


def _first_free_men_row(values: list, header_idx: int, men_col: int):
    """Индекс (0-based по values) первой строки ниже заголовка с пустым Men. None если нет.

    Опирается на то, что свободные слоты несут номер в колонке «#» (1–25) — иначе Sheets API
    обрезал бы полностью пустые хвостовые строки и слот бы «пропал» (→ no_slot, безопасно:
    Аня получит алерт вписать вручную, порчи данных нет)."""
    for i in range(header_idx + 1, len(values)):
        row = values[i]
        cell = row[men_col] if men_col < len(row) else None
        if cell is None or str(cell).strip() == "":
            return i
    return None


def _write_guest_sync(tab_name: str, fields: dict) -> str:
    """Синхронная запись гостя в муж-блок вкладки ивента. Возврат статуса (см. append_...)."""
    _ensure_clients()
    sid = settings.google_guest_sheet_id
    ss = _sheets.spreadsheets()
    title = _find_event_tab(ss, sid, tab_name)
    if title is None:
        return "no_tab"
    values = ss.values().get(spreadsheetId=sid, range=f"'{title}'").execute().get("values", [])
    if not values:
        return "bad_layout"
    header_idx = 0  # во всех гостевых вкладках заголовок — первая строка
    cols = _guest_columns(values[header_idx])
    if not cols:
        return "bad_layout"
    free = _first_free_men_row(values, header_idx, cols["men"])
    if free is None:
        return "no_slot"
    row_num = free + 1  # 1-based строка листа
    # точечные обновления только по нашим полям с непустым значением (Pago/Photos/Notes не трогаем)
    data = [{"range": f"'{title}'!{_col_letter(cols[f] + 1)}{row_num}", "values": [[v]]}
            for f, v in fields.items() if f in cols and v not in (None, "")]
    if not data:
        return "no_data"
    ss.values().batchUpdate(spreadsheetId=sid, body={
        "valueInputOption": "RAW", "data": data}).execute()
    return "written"


async def append_guest_to_event_tab(tab_name: str, name: str, email: str, phone: str,
                                    age: str, profession: str) -> str:
    """Вписать гостя в мужской блок вкладки ивента (книга Ани). Колонки по заголовку,
    первый свободный слот. Возврат: written | no_tab | no_slot | bad_layout | no_data.

    Не создаёт вкладку, не трогает Pago/Photos/Notes и женский блок."""
    fields = {"men": name, "emails": email, "number": phone,
              "age": age, "profession": profession}
    return await asyncio.to_thread(_write_guest_sync, tab_name, fields)
