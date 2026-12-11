"""Отправка ответов в WhatsApp через Wazzup24 с антибан-задержками.

Бабблы (messages[] от AI, 1-4) шлём ПОСЛЕДОВАТЕЛЬНО, перед каждым — пауза
clamp(len/25, 2, 8) + рандом 1.5-3.5с (имитация чтения/набора, как WF1). Реального
typing-статуса у Wazzup нет — только задержка. Успешно отправленное пишем в messages.

Медиа ивента (фото/видео, several в ряд — actions.py _send_event_media) шлётся с
короткой паузой MEDIA_MIN/MAX_DELAY (0.5-1.2с), а не текстовой: Wazzup не умеет слать
несколько вложений одним запросом (нет альбома в API), поэтому чтобы WhatsApp визуально
сгруппировал фото рядом — паузу между ними держим короче, чем между текстовыми бабблами.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import random
import re
import time
from collections import deque
from datetime import datetime

import httpx

import booking
import db
import escalation
from config import settings
import tg_channel
import tg_keyboards
from phones import canonical_phone, is_tg

logger = logging.getLogger("matchmatch.sender")

WAZZUP_SEND_URL = "https://api.wazzup24.com/v3/message"

MIN_DELAY = 2.0
MAX_DELAY = 8.0
CHARS_PER_SEC = 25.0     # base = len/25
RANDOM_MIN = 1.5
RANDOM_MAX = 3.5

# Пауза между фото/видео ивента (галерея из нескольких медиа подряд, actions.py
# _send_event_media) — короче обычной текстовой паузы, чтобы WhatsApp визуально
# группировал их рядом (Wazzup не умеет слать альбом одним запросом — см. sender.py:1).
MEDIA_MIN_DELAY = 0.5
MEDIA_MAX_DELAY = 1.2


# Telegram (владелица 2026-11-29: «очень долго отвечает»): антибан WhatsApp тут не нужен — «печатает» короче:
# clamp(len/40, 1, 4) + рандом 0.5-1.5 → 1.5-5.5 с на пузырь (WhatsApp: 3.5-11.5 с, как было)
TG_CHARS_PER_SEC = 40.0
# Рита 2026-12-07: «8 seconds between responses is too long, can it be 2 seconds?» — около 2 с между сообщениями
TG_MIN_DELAY, TG_MAX_DELAY = 1.0, 1.5
TG_RANDOM_MIN, TG_RANDOM_MAX = 0.3, 0.9


def compute_delay(text: str, tg: bool = False) -> float:
    """Пауза перед сообщением (сек). WhatsApp — антибан: clamp(len/25, 2, 8) + рандом 1.5-3.5.
    Telegram — около 2 с: clamp(len/40, 1, 1.5) + рандом 0.3-0.9 (Рита 2026-12-07)."""
    if tg:
        base = max(TG_MIN_DELAY, min(TG_MAX_DELAY, len(text or "") / TG_CHARS_PER_SEC))
        return round((base + random.uniform(TG_RANDOM_MIN, TG_RANDOM_MAX)) * 10) / 10
    base = len(text or "") / CHARS_PER_SEC
    base = max(MIN_DELAY, min(MAX_DELAY, base))
    total = base + random.uniform(RANDOM_MIN, RANDOM_MAX)
    return round(total * 10) / 10


def compute_media_delay() -> float:
    """Антибан-задержка между медиа ивента (сек): рандом 0.5-1.2 (см. MEDIA_MIN/MAX_DELAY)."""
    return round(random.uniform(MEDIA_MIN_DELAY, MEDIA_MAX_DELAY) * 10) / 10


# Память недавних отправок (в процессе): по ней эхо-вебхук Wazzup отличает НАШЕ
# сообщение (бот/CRM через API) от ответа Ани с телефона. Пишем ДО запроса в Wazzup —
# эхо может прийти раньше, чем строка исходящего сохранится в БД.
RECENT_SENT_WINDOW_SEC = 30 * 60
_recent_sent: dict[str, deque] = {}


def _norm_text(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def remember_sent(phone_or_chat: str, text: str) -> None:
    """Запомнить исходящий текст для сверки с эхом (окно RECENT_SENT_WINDOW_SEC)."""
    key = canonical_phone(phone_or_chat)
    if not key or not text:
        return
    q = _recent_sent.setdefault(key, deque(maxlen=50))
    q.append((_norm_text(text), time.monotonic()))


def was_sent_recently(phone: str, text: str) -> bool:
    """Отправляли ли мы (бот/CRM) этот текст этому номеру за последние 30 минут."""
    q = _recent_sent.get(canonical_phone(phone))
    if not q:
        return False
    border = time.monotonic() - RECENT_SENT_WINDOW_SEC
    norm = _norm_text(text)
    return any(t == norm and ts >= border for t, ts in q)


def _alert_key(chat_id: str) -> str:
    """Ключ лида для алерта: 'tg_…' как есть, номер WhatsApp — с префиксом wa_."""
    return chat_id if is_tg(chat_id) else "wa_" + chat_id


async def send_one(chat_id: str, text: str, reply_markup: dict | None = None) -> bool:
    """Отправить одно сообщение лиду. True при успехе, False при ошибке (не бросает).

    chat_id — номер БЕЗ префикса wa_ (срезает вызывающий send) → Wazzup;
    ключ 'tg_<id>' (Telegram-лид, префикс не срезается) → бот для лидов в Telegram.
    reply_markup — клавиатура Telegram (tg_keyboards); для WhatsApp игнорируется.
    """
    remember_sent(chat_id, text)
    if is_tg(chat_id):
        try:
            await tg_channel.send_text(chat_id, text, reply_markup)
            return True
        except Exception as e:
            if tg_channel.is_unreachable(e):
                # лид заблокировал бота / удалил аккаунт: снимаем догон, иначе планировщик
                # пытался бы каждый тик. Напишет снова — таймеры взведутся как обычно.
                logger.warning("Telegram: лид недоступен [%s]: %s", chat_id, e)
                try:
                    await db.update_lead_fields(chat_id, next_followup_at=None)
                except Exception:
                    logger.exception("не смогла снять догон недоступному лиду [%s]", chat_id)
            else:
                logger.exception("Telegram send_one failed: %s", chat_id)
            await escalation.notify_error("sender.send_one", repr(e), chat_id)
            return False
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                WAZZUP_SEND_URL,
                headers={
                    "Authorization": f"Bearer {settings.wazzup_token}",
                    "Content-Type": "application/json",
                },
                json={
                    "channelId": settings.wazzup_channel_id,
                    "chatType": "whatsapp",
                    "chatId": chat_id,
                    "text": text,
                },
            )
            r.raise_for_status()
        return True
    except Exception as e:
        logger.exception("Wazzup send_one failed: chat_id=%s", chat_id)
        # technical-алерт (throttled внутри notify_error); не роняем отправку.
        await escalation.notify_error("sender.send_one", repr(e), _alert_key(chat_id))
        return False


_LINK_PLACEHOLDERS = (("[course_link]", "course_link"), ("[event_link]", "event_link"))

# Лид ЯВНО просит ссылку → разрешаем повтор (иначе Layer 2 дропнет уже отправленную).
_LINK_REQUEST_RE = re.compile(
    r"\b(manda|m[aá]ndame|p[aá]sa(me)?|env[ií]a(me)?|dame|comparte)\b.{0,20}\b(link|enlace|liga)\b|"
    r"\bd[oó]nde\s+(reservo|pago|compro|es)\b|\bel\s+link\b|\bla\s+liga\b",
    re.IGNORECASE)


def _is_link_request(text: str) -> bool:
    """Явная просьба лида прислать ссылку — тогда дедуп Layer 2 не применяем."""
    return bool(_LINK_REQUEST_RE.search(text or ""))

# Переменные события для сценариев приглашения/цены (№2/№15/№51). Подставляются из
# app_settings в пути отправки бота (аналог _fill_event в планировщике для №47).
_EVENT_VAR_KEYS = ("event_address", "event_date", "event_time",
                   "event_start", "event_end",
                   "event_price_member", "event_price_nonmember",
                   # следующая ступень цены (сайт: 6000 → 7000 → 8000), режим rag
                   "event_price_next",
                   # предпродажа до даты, день недели ивента, зачёркнутая цена (2026-10-22)
                   "event_presale_until", "event_weekday", "event_promo",
                   # тема ивента («Esta vez es una noche de máscaras 🎭»); пусто → без фразы
                   "event_theme_phrase",
                   # цена ивента как в карточке Ани: «~9000 MXN~ $6,000 MXN» (решение владелицы 2026-10-27)
                   "event_precio")

# Испанские месяцы для человекочитаемой даты в сообщениях лиду.
_ES_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
              "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def _fmt_date_es(iso: str) -> str:
    """'2026-07-22' → '22 de julio'. Не-ISO строку возвращаем как есть.

    event_date в app_settings хранится в ISO (единый источник для планировщика и
    формы CRM); лиду показываем по-испански, без года (решение владелицы 2026-10-22).
    """
    try:
        d = datetime.strptime((iso or "").strip(), "%Y-%m-%d")
    except (ValueError, TypeError):
        return iso or ""
    return f"{d.day} de {_ES_MONTHS[d.month - 1]}"


_ES_WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
# Производные токены: значение считается из другой настройки.
_DERIVED_KEYS = {"event_weekday": "event_date", "event_promo": "event_price_old",
                 "event_precio": ("event_price_nonmember", "event_price_old")}


def precio_evento(settings: dict) -> str | None:
    """«~9000 MXN~ $6,000 MXN» (зачёркнутая старая и текущая) или «$6,000 MXN» без старой; цены нет — None."""
    nuevo = re.sub(r"\D", "", settings.get("event_price_nonmember") or "")
    if not nuevo:
        return None
    viejo = re.sub(r"\D", "", settings.get("event_price_old") or "")
    actual = f"${int(nuevo):,} MXN"
    return f"~{viejo} MXN~ {actual}" if viejo and viejo != nuevo else actual


def _iso_date(v: str):
    try:
        return datetime.strptime((v or "").strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def event_token_value(key: str, settings: dict, today=None) -> str | None:
    """Значение токена ивента для лида. None — подставить нечего (баббл не отправляем).

    event_date / event_presale_until — по-испански без года; event_presale_until в прошлом —
    None (срок предпродажи прошёл). event_weekday — день недели из event_date.
    event_promo — « ~9,000 MXN~» (зачёркнутая старая цена) или пусто, если event_price_old нет.
    """
    if key == "event_precio":
        return precio_evento(settings)
    if key == "event_promo":
        old = (settings.get("event_price_old") or "").strip()
        return f" ~{old} MXN~" if old else ""
    if key == "event_theme_phrase":
        # необязательная фраза: пусто или нет ключа — пустая строка, пузырь не выпадает
        return (settings.get("event_theme_phrase") or "").strip()
    if key == "event_weekday":
        d = _iso_date(settings.get("event_date"))
        return _ES_WEEKDAYS[d.weekday()] if d else None
    val = (settings.get(key) or "").strip()
    if not val:
        return None
    if key == "event_presale_until":
        d = _iso_date(val)
        if d is None:
            return None
        if today is None:
            from zoneinfo import ZoneInfo
            today = datetime.now(ZoneInfo("America/Mexico_City")).date()
        return _fmt_date_es(val) if d >= today else None
    if key == "event_date":
        return _fmt_date_es(val)
    return val


async def _fill_event_vars(text: str) -> str | None:
    """Подставить переменные события [event_address]/[event_date]/… из app_settings.

    Ивент выключен или нужный ключ пуст → None (баббл не отправляется). Запрос в БД —
    только если в тексте реально есть такой плейсхолдер. Значения — event_token_value.
    [event_promo] — условный: зачёркнутая старая цена (WhatsApp/Telegram рендерят ~текст~
    как strikethrough), если задана event_price_old, иначе пустая строка. Без слова «antes»
    (просьба владелицы 2026-08-31).
    """
    present = [k for k in _EVENT_VAR_KEYS if f"[{k}]" in text]
    if not present and "[event_link]" not in text:
        return text
    keys = set()
    for k in present:
        d = _DERIVED_KEYS.get(k, k)
        keys |= set(d) if isinstance(d, tuple) else {d}
    keys = sorted(keys | {"event_active"})
    s = await db.get_settings(keys)
    # Ивент выключен (прошёл/не анонсирован) или нужное значение не задано — баббл с
    # датой/ценой/адресом/ссылкой ивента НЕ отправляем (None = дроп), а не шлём «дыру»
    # вида «El precio es de  MXN» или дату прошедшего ивента.
    if s.get("event_active") != "1":
        logger.info("ивент выключен — баббл с данными ивента не отправляю: %r", text[:120])
        return None
    values = {k: event_token_value(k, s) for k in present}
    missing = [k for k, v in values.items() if v is None]
    if missing:
        logger.warning("пустое значение ивента %s — баббл не отправляю: %r", missing, text[:120])
        return None
    for k, v in values.items():
        text = text.replace(f"[{k}]", v)
    if "event_theme_phrase" in values and not values["event_theme_phrase"]:
        # пустой токен не оставляет лишних пробелов: «…seria. [event_theme_phrase]» → «…seria.»
        text = re.sub(r"[ \t]+(\n|$)", r"\1", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
    return text


async def _fill_booking_vars(text: str, phone: str | None = None) -> str:
    """[horario_llamada] → ventana real de las 3 agendas (booking.hours_text_now()),
    para que el prompt lo mencione PROACTIVAMENTE al preguntar día/hora de la
    videollamada (pedido directo de la dueña, 2026-09-21), igual mecanismo que
    _fill_event_vars. Sin el token en el texto, no toca la BD.

    booking._load_schedules ya absorbe los fallos de BD (fallback a defaults sin
    relanzar) — este except solo cubre un bug real (ej. atributo/None inesperado).
    Alertamos igual: mostrarle al lead un horario fijo aquí sería repetir EXACTO el
    bug que esta feature vino a eliminar (el «8am a 10pm» inventado de #53)."""
    if "[horario_llamada]" not in text:
        return text
    try:
        hours = await booking.hours_text_now()
    except Exception as e:
        logger.exception("sender: no pude leer horario_llamada, dejo el fallback")
        await escalation.notify_error("sender._fill_booking_vars", repr(e), phone)
        hours = "7am a 2pm"
    return text.replace("[horario_llamada]", f"{hours}, hora de Ciudad de México")


async def _fill_link_placeholders(text: str, phone: str | None = None,
                                  allow_repeat: bool = False) -> str | None:
    """Подставить ссылки из app_settings в [course_link]/[event_link].

    Ссылка задана → подставляем. Ссылка пустая → возвращаем None (баббл не отправляем,
    чтобы лид не получил «... aquí: » без ссылки). Плейсхолдеры вынесены в отдельные
    бабблы (см. миграцию 005), поэтому дроп баббла не рвёт остальной текст.

    Layer 2 (дедуп): если баббл только про ссылку, а её уже слали этому лиду — дропаем,
    чтобы не спамить повтором. Исключение — allow_repeat=True (лид явно просит ссылку).
    """
    present = [(ph, key) for ph, key in _LINK_PLACEHOLDERS if ph in text]
    if not present:
        return text
    settings_map = await db.get_settings([key for _, key in present])
    # Сначала проверяем ВСЕ: если хоть одна нужная ссылка пуста — дропаем баббл целиком
    # (не подставляем частично, чтобы не потерять уже вставленное и не оставить дыру).
    if any(not (settings_map.get(key) or "").strip() for _, key in present):
        return None
    if phone and not allow_repeat:
        for _ph, key in present:
            if await db.link_already_sent(phone, settings_map[key].strip()):
                logger.info("ссылка [%s] уже отправлена %s — дропаю баббл", key, phone)
                return None
    for ph, key in present:
        text = text.replace(ph, settings_map[key].strip())
    return text


async def _send_content_uri(phone: str, url: str, where: str, delay: float,
                            caption: str | None = None) -> bool:
    """Отправить медиа (contentUri) в WhatsApp через Wazzup. Не бросает → bool.

    Фото и видео шлются одним и тем же полем contentUri (Wazzup определяет тип по файлу).
    delay — антибан-пауза перед отправкой, вызывающий сам решает какая (обычная или
    короткая для галереи, см. compute_media_delay).

    caption — необязательная подпись, отправляется ОТДЕЛЬНЫМ текстовым сообщением
    ПЕРЕД медиа (не то же сообщение). Найдено 2026-09-13 в проде (живой алерт с
    телом ответа Wazzup): text+contentUri в ОДНОМ запросе Wazzup отклоняет как
    INVALID_MESSAGE_DATA (поля ["text","contentUri"]) — раньше предполагалось, что
    Wazzup сам прикрепляет caption к медиа, это оказалось неверно для НОВОГО
    сообщения (не только для редактирования уже отправленного, как думали раньше).
    """
    if not url:
        return False
    chat_id = phone.replace("wa_", "", 1)
    since = _reply_started.get()
    await asyncio.sleep(delay)
    if taken_over_since(phone, since):
        logger.warning("медиа не отправлено [%s]: чат забрал человек", phone)
        return False
    if caption:
        await send_one(chat_id, caption)
        await asyncio.sleep(1.0)  # короткая пауза перед самим медиа, как между обычными бабблами
    if is_tg(phone):
        # Telegram: фото/видео по публичной ссылке (тип по расширению)
        try:
            await tg_channel.send_typing(phone, "upload_video" if tg_channel.media_kind(url) == "video"
                                         else "upload_photo")
            await tg_channel.send_media(phone, url)
        except Exception as e:
            logger.exception("Telegram %s failed: %s", where, phone)
            await escalation.notify_error(f"sender.{where}", repr(e), phone)
            return False
        return True
    payload = {
        "channelId": settings.wazzup_channel_id,
        "chatType": "whatsapp",
        "chatId": chat_id,
        "contentUri": url,
    }
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(
                WAZZUP_SEND_URL,
                headers={
                    "Authorization": f"Bearer {settings.wazzup_token}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            r.raise_for_status()
    except httpx.HTTPStatusError as e:
        # Тело ответа Wazzup обычно содержит РЕАЛЬНУЮ причину (напр. "file too large",
        # неверный формат) — repr(e) её не включает, только код статуса. Найдено
        # 2026-09-13: видео 15.4 МБ упало с 400, но алерт показал только код без
        # причины, пришлось лезть в API вручную, чтобы понять, что не так.
        body = e.response.text[:500] if e.response is not None else ""
        logger.exception("Wazzup %s failed: chat_id=%s, body=%s", where, chat_id, body)
        await escalation.notify_error(f"sender.{where}", f"{e!r} | body={body}", phone)
        return False
    except Exception as e:
        logger.exception("Wazzup %s failed: chat_id=%s", where, chat_id)
        await escalation.notify_error(f"sender.{where}", repr(e), phone)
        return False
    return True


async def send_image(phone: str, image_url: str) -> bool:
    """Отправить картинку-приглашение в WhatsApp через Wazzup (contentUri). Не бросает.

    Одиночное сообщение (не галерея) — обычная антибан-пауза, как у текстовых бабблов.
    """
    ok = await _send_content_uri(phone, image_url, "send_image", compute_delay(""))
    if ok:
        await db.save_outbound(phone, "[изображение отправлено]")
        logger.info("картинка отправлена лиду %s", phone)
    return ok


async def send_media(phone: str, url: str, media_type: str = "image",
                     event_date: str | None = None, caption: str | None = None) -> bool:
    """Отправить медиа с ивента (фото/видео) лиду. Маркер в messages — дедуп по типу.

    event_date → дедуп в рамках конкретного ивента (вар. B): маркер с датой.
    Короткая пауза (compute_media_delay) — шлётся пачкой (галерея), см. actions.py
    _send_event_media. caption — необязательная подпись к медиа (напр. анонс explainer-
    видео "aquí respondo las dudas más frecuentes...", см. ai.py _maybe_announce_event_video)."""
    ok = await _send_content_uri(phone, url, "send_media", compute_media_delay(), caption)
    if ok:
        marker = db.media_marker(media_type, event_date) or "[media ивента отправлено]"
        await db.save_outbound(phone, marker)
        logger.info("media ивента (%s) отправлено лиду %s", media_type, phone)
    return ok


async def render_bubbles(messages: list, phone: str | None = None,
                         allow_repeat_links: bool = True) -> list[str]:
    """Подставить переменные события и ссылки в бабблы → готовые к отправке строки.

    Пустые бабблы и те, где ссылку дропнул дедуп/пустое значение, отсеиваются.
    Используется и реальной отправкой (send), и предпросмотром в CRM (phone=None,
    allow_repeat_links=True — дедуп ссылок не применяем, показываем как есть).
    """
    out = []
    for text in messages:
        text = await _fill_event_vars(text)           # переменные события (№2/№15/№51)
        if text is None:
            continue  # ивент выключен / значение не задано → баббл не отправляем
        text = await _fill_booking_vars(text, phone)  # [horario_llamada] видеозвонка
        # ссылки (course/event); пусто ИЛИ уже слали (дедуп) → дроп баббла
        text = await _fill_link_placeholders(text, phone, allow_repeat_links)
        if text and text.strip():
            out.append(text)
    return out


# Финальная проверка перед отправкой лиду: служебный текст наружу не уходит никогда.
# Ловим недоподставленные плейсхолдеры, куски JSON/ответа модели, трейсбеки/ошибки.
_SERVICE_PATTERNS = (
    ("плейсхолдер", re.compile(r"\[[a-z][a-z0-9_]{2,}\]")),                 # [event_promo], [course_link]
    ("плейсхолдер", re.compile(r"\[(?:имя|dirección|hora|horario)[^\]]{0,40}\]", re.IGNORECASE)),
    ("пометка сценария", re.compile(r"\[(?:Gu[ií]a para AI|SI (?:YA|A[UÚ]N))", re.IGNORECASE)),
    ("пометка сценария", re.compile(r"^\s*\[\d\]")),                          # [1] вариант ответа
    ("JSON", re.compile(r'"[A-Za-z_]+"\s*:')),                              # "messages": …
    ("JSON", re.compile(r"^\s*[\[{]\s*[\]}\"']?")),                         # начинается с { или [
    ("поле модели", re.compile(r"\b(?:funnel_stage|used_scenario_id|needs_escalation|"
                               r"send_invitation|extracted|escalate_reason|scenario_id)\b")),
    ("ошибка", re.compile(r"Traceback \(most recent call last\)|\b[A-Z]\w*(?:Error|Exception)\b"
                          r"|\bHTTP\s?[45]\d\d\b")),
    ("пустышка", re.compile(r"^\s*(?:None|null|undefined|NaN|\{\}|\[\])\s*$")),
)


# Метка в квадратных скобках ([event_date], [что-то]) — не уходит никогда (решение владелицы 2026-10-26).
_METKA_RE = re.compile(r"\[[^\]\n]{1,40}\]")
SAFE_TEXT = "Déjame confirmarte los detalles y te escribo en un ratito 🤍"


# Менеджеры (Рита, Мила) лиду не называются никогда: всё от лица Ани (решение владелицы 2026-10-27).
_EQUIPO_RE = re.compile(r"\b(?:Rita|Mila|Рита|Мила)\b")


def sin_equipo(text: str) -> str:
    """Текст без предложений, где назван менеджер; пусто — нечего отправлять."""
    partes = re.split(r"(?<=[.!?¡¿])\s+|\n+", text or "")
    return " ".join(p for p in partes if p.strip() and not _EQUIPO_RE.search(p)).strip()


def sin_metkas(text: str) -> str:
    """Текст без предложений, где осталась метка; пусто — нечего отправлять."""
    partes = re.split(r"(?<=[.!?¡¿])\s+|\n+", text or "")
    keep = [p for p in partes if p.strip() and not _METKA_RE.search(p)]
    return " ".join(keep).strip()


def service_text_reason(text: str) -> str | None:
    """Почему баббл нельзя отправлять лиду (служебный текст) или None, если всё чисто."""
    for reason, rx in _SERVICE_PATTERNS:
        if rx.search(text or ""):
            return reason
    return None


# Проверка «лид написал ещё раз, пока бот отвечает» для текущей обработки (ставит main на время
# разбора залпа; вне разбора — всегда False). ContextVar: у каждой обработки своя.
_interrupt_check: contextvars.ContextVar = contextvars.ContextVar("interrupt_check", default=None)
_interrupt_hit: contextvars.ContextVar = contextvars.ContextVar("interrupt_hit", default=None)


_reply_started: contextvars.ContextVar = contextvars.ContextVar("reply_started", default=None)

# Когда человек забрал чат (Аня: «Общаюсь лично» / «Бот больше не пишет» в CRM или боте «Лиды»,
# ручное сообщение из CRM, ответ с телефона). Всё это идёт через этот же процесс, поэтому
# хватает памяти: ответ бота, начатый раньше, дальше не отправляется — ни текст, ни медиа.
# Смена режима самим ботом (эскалация, блок) сюда не пишется и его отправку не обрывает.
_takeover_at: dict[str, float] = {}


def note_human_takeover(phone: str) -> None:
    """Отметить: человек только что забрал чат (бот не досылает начатый ответ)."""
    key = canonical_phone(phone)
    if key:
        _takeover_at[key] = time.monotonic()


def taken_over_since(phone: str, since: float | None) -> bool:
    """Забрал ли человек чат после момента since (начало обработки/отправки)."""
    if since is None:
        return False
    at = _takeover_at.get(canonical_phone(phone))
    return at is not None and at >= since


def _reply_started_at() -> float:
    """Начало текущей обработки залпа (ставит main), вне её — сейчас."""
    return _reply_started.get() or time.monotonic()


def set_interrupt_check(fn) -> None:
    """Включить проверку прерывания для текущей обработки (fn() → True: пришло новое).
    Заодно запоминаем начало обработки — для проверки «чат забрал человек»."""
    _interrupt_check.set(fn)
    _interrupt_hit.set([False])
    _reply_started.set(time.monotonic())


def interrupted() -> bool:
    """Пришло новое сообщение лида во время текущей обработки (и запомнить это)."""
    hit = _interrupt_hit.get()
    if hit and hit[0]:
        return True
    fn = _interrupt_check.get()
    try:
        now = bool(fn and fn())
    except Exception:
        logger.exception("sender: проверка прерывания упала — продолжаю отправку")
        now = False
    if now and hit is not None:
        hit[0] = True
    return now


TYPING_REFRESH_SEC = 4.0   # «печатает» в Telegram гаснет через ~5 с — обновляем чаще


async def _pause(phone: str, delay: float) -> None:
    """Антибан-пауза перед пузырём; лиду из Telegram всё это время видно «печатает…»."""
    if not is_tg(phone):
        await asyncio.sleep(delay)
        return
    left = delay
    while left > 0:
        await tg_channel.send_typing(phone)
        step = min(TYPING_REFRESH_SEC, left)
        await asyncio.sleep(step)
        left -= step


# Не больше одного смайлика на весь ответ лиду, включая её готовые тексты (решение владелицы 2026-11-26:
# «оставь один в сообщении, макс 1 раз»; Аня руками — ~1% сообщений со смайликом). Первый оставляем.
# Флаги (🇷🇺) — не смайлики, не трогаем.
_EMOJI_SEND_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]\uFE0F?(?:[\U0001F3FB-\U0001F3FF])?")


CARD_HEAD = "El evento sería:"     # guion_evento.tarjeta
SALUDO_HEAD = "Hola! Soy Anna, fundadora de Match Match Agency"   # приветствие greeting_hola (2026-12-11)
SALUDO_MAX_EMOJI = 2


def un_emoji(bubbles: list) -> list:
    out, visto = [], False
    for b in bubbles:
        if not isinstance(b, str):
            out.append(b)
            continue
        if CARD_HEAD in b:                        # и после описания ивента в том же сообщении (2026-12-11)
            out.append(b)                         # карточка ивента (guion_evento): 🗓️ 💸 📍 — значки, не смайлики
            continue
        if b.startswith(SALUDO_HEAD) and not visto:
            # приветствие Ани одним сообщением (2026-12-11, Арина): до двух смайликов, дальше в ответе — ни одного
            n = 0

            def keep_two(m):
                nonlocal n
                n += 1
                return m.group(0) if n <= SALUDO_MAX_EMOJI else ""
            nb = _EMOJI_SEND_RE.sub(keep_two, b)
            out.append(re.sub(r"[ \t]{2,}", " ", nb).replace(" \n", "\n").strip() if nb != b else b)
            visto = visto or n > 0
            continue
        def keep_first(m):
            nonlocal visto
            if visto:
                return ""
            visto = True
            return m.group(0)
        nb = _EMOJI_SEND_RE.sub(keep_first, b)
        nb = re.sub(r"[ \t]{2,}", " ", nb).replace(" \n", "\n").strip() if nb != b else b
        if nb:
            out.append(nb)
    return out or bubbles


async def send(phone: str, messages: list, allow_repeat_links: bool = False,
               keyboard: dict | None = None) -> int:
    """Отправить бабблы лиду последовательно с задержками. Вернуть число отправленных.

    phone — 'wa_<digits>' (для Wazzup срезаем префикс) или 'tg_<id>' (Telegram, префикс
    остаётся — по нему send_one выбирает канал). Успешные пишем в messages.
    Одно упавшее сообщение не прерывает остальные и не роняет вызов.

    allow_repeat_links — разрешить повтор уже отправленной ссылки (лид явно просит).
    По умолчанию False: Layer 2 дедуп дропает баббл с уже отправленной лиду ссылкой.
    keyboard — клавиатура Telegram к ПОСЛЕДНЕМУ сообщению (tg_keyboards.for_reply).
    """
    chat_id = phone.replace("wa_", "", 1)
    bubbles = await render_bubbles(messages, phone, allow_repeat_links)
    clean, con_metka = [], []
    for text in bubbles:
        if _EQUIPO_RE.search(text):
            # имя менеджера: предложение не уходит, разработчику алерт — найти источник
            logger.error("sender: имя менеджера в ответе %s: %r", phone, text[:200])
            try:
                await escalation.notify_error("sender.equipo", f"имя менеджера в ответе: {text[:300]!r}", phone)
            except Exception:
                logger.exception("sender: алерт об имени менеджера не ушёл [%s]", phone)
            text = sin_equipo(text)
            if not text:
                continue
        if _METKA_RE.search(text):
            # незаполненная метка: пузырь не уходит как есть — без предложений с меткой, Ане алерт
            con_metka.append(text)
            text = sin_metkas(text)
            if not text:
                continue
        reason = service_text_reason(text)
        if reason:
            # Лиду не уходит; алерт с куском текста — чтобы найти и починить источник.
            logger.error("sender: баббл со служебным текстом (%s) НЕ отправлен %s: %r",
                         reason, phone, text[:300])
            await escalation.notify_error("sender.guard", f"{reason}: {text[:300]!r}", phone)
            continue
        clean.append(text)
    if con_metka:
        logger.error("sender: метка не подставилась %s: %r", phone, [t[:200] for t in con_metka])
        try:
            await escalation.notify_placeholder(phone, con_metka)
        except Exception:
            logger.exception("sender: алерт о метке не ушёл [%s]", phone)
        if not clean:
            clean = [SAFE_TEXT]          # лиду — безопасный текст без меток
    bubbles = un_emoji(clean)
    sent = 0
    since = _reply_started_at()
    # клавиатура Telegram к последнему сообщению; без своей — убрать оставшуюся открытой
    markup = tg_keyboards.for_send(phone, keyboard)
    for i, text in enumerate(bubbles):
        await _pause(phone, compute_delay(text, tg=is_tg(phone)))
        # Лид написал ещё раз, пока бот отвечал: устаревшие пузыри не шлём, уже ушедшие —
        # в истории; новый разбор возьмёт их в память (решение владелицы 2026-10-23).
        if interrupted():
            logger.info("отправка прервана [%s]: пришло новое сообщение лида — не шлю %d из %d",
                        phone, len(bubbles) - i, len(bubbles))
            break
        # Аня забрала чат, пока бот готовил/«печатал» ответ — остальное не шлём (2026-11-25).
        if taken_over_since(phone, since):
            logger.warning("отправка остановлена [%s]: чат забрал человек — не шлю %d из %d",
                           phone, len(bubbles) - i, len(bubbles))
            break
        if markup and i == len(bubbles) - 1:
            ok = await send_one(chat_id, text, reply_markup=markup)
            if ok:
                tg_keyboards.sent(phone, markup)
        else:
            ok = await send_one(chat_id, text)
        if ok:
            sent += 1
            # save_outbound сама логирует и НЕ бросает (потеря записи не критична)
            await db.save_outbound(phone, text)
    logger.info("отправлено %d/%d лиду %s", sent, len(messages), phone)
    return sent
