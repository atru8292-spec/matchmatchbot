"""Канал Telegram для лидов (2026-11-25, вместо WhatsApp): бот, которому пишут лиды.

Здесь только транспорт — разбор входящего Update во внутренний контракт (NormalizedMessage,
как у Wazzup), отправка текста/медиа, индикатор «печатает» и скачивание файлов. Вся логика
(фильтры, ручной режим, AI, запись, алерты) общая с WhatsApp — main.py/sender.py.

Ключ лида — 'tg_<user_id>' (в личке chat_id == user_id). Медиа в meta.content_uri хранится
как 'tgfile:<file_id>': ссылка Telegram на файл содержит токен бота — в БД её не кладём,
скачиваем по file_id в момент обработки (download_file).
"""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone

import httpx

from config import settings
from normalize import NormalizedMessage
from phones import TG_PREFIX

logger = logging.getLogger("matchmatch.tg_channel")

API_BASE = "https://api.telegram.org"
FILE_SCHEME = "tgfile:"
# Telegram Bot API отдаёт ботам файлы до 20 МБ (больше — getFile вернёт ошибку).
MAX_FILE_BYTES = 20 * 1024 * 1024

_MEDIA_PLACEHOLDER = {
    "photo": "[photo received]",
    "voice": "[voice message]",
    "video": "[video]",
    "document": "[document]",
}

# Первое сообщение в Telegram — кнопка «Старт» (/start [метка]). Для бота это приветствие лида.
START_TEXT = "Hola"
_START_RE = re.compile(r"^/start(?:@\w+)?(?:\s+(\S+))?\s*$", re.IGNORECASE)
_COMMAND_RE = re.compile(r"^/\w+")


def chat_id_of(phone: str) -> str:
    """'tg_123' → '123' (chat_id лички = user_id)."""
    return phone.strip()[len(TG_PREFIX):]


def _api_url(method: str) -> str:
    return f"{API_BASE}/bot{settings.tg_lead_bot_token}/{method}"


def _user_name(user: dict) -> str:
    """Имя для CRM: «Имя Фамилия (@username)»; пусто — 'TG Lead'."""
    name = " ".join(p.strip() for p in (user.get("first_name"), user.get("last_name"))
                    if isinstance(p, str) and p.strip())
    uname = user.get("username")
    if isinstance(uname, str) and uname.strip():
        name = f"{name} (@{uname.strip()})" if name else f"@{uname.strip()}"
    return name or "TG Lead"


_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{4,32}$")


def username_of(update: dict) -> str | None:
    """@username автора (без @) или None — у многих в Telegram его нет."""
    user = ((update or {}).get("message") or {}).get("from") or {}
    u = user.get("username")
    return u if isinstance(u, str) and _USERNAME_RE.match(u) else None


def profile_url(phone: str, username: str | None) -> str:
    """Ссылка на профиль лида (написать ему лично, 2026-11-26): t.me/<username>; без username —
    tg://user?id=<id> (откроется в приложении Telegram, если его приватность это разрешает)."""
    if username and _USERNAME_RE.match(username):
        return f"https://t.me/{username}"
    return f"tg://user?id={chat_id_of(phone)}"


def sender_id(update: dict) -> int | None:
    """user_id автора личного сообщения (None — не личное сообщение/не message)."""
    msg = update.get("message") if isinstance(update, dict) else None
    if not isinstance(msg, dict):
        return None
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    if chat.get("type") != "private" or user.get("is_bot"):
        return None
    uid = user.get("id")
    return uid if isinstance(uid, int) else None


def normalize_update(update: dict) -> NormalizedMessage | None:
    """Telegram Update → NormalizedMessage или None (отбросить).

    Берём только новые личные сообщения от людей (message в private-чате). Правки, группы,
    каналы, служебные апдейты и команды, кроме /start, — None.
    """
    uid = sender_id(update)
    if uid is None:
        return None
    msg = update["message"]
    user = msg.get("from") or {}
    text = msg.get("text") if isinstance(msg.get("text"), str) else ""
    caption = msg.get("caption").strip() if isinstance(msg.get("caption"), str) else ""
    meta_extra: dict = {}

    content_type = "text"
    file_id = None
    if msg.get("photo"):
        content_type = "photo"
        sizes = [p for p in msg["photo"] if isinstance(p, dict) and p.get("file_id")]
        # самый большой размер — последний (Telegram сортирует по возрастанию)
        file_id = sizes[-1]["file_id"] if sizes else None
    elif isinstance(msg.get("voice"), dict) or isinstance(msg.get("audio"), dict):
        content_type = "voice"
        file_id = (msg.get("voice") or msg.get("audio")).get("file_id")
    elif isinstance(msg.get("video"), dict) or isinstance(msg.get("video_note"), dict):
        content_type = "video"
        file_id = (msg.get("video") or msg.get("video_note")).get("file_id")
    elif isinstance(msg.get("document"), dict):
        doc = msg["document"]
        # фото, отправленное «файлом», — тоже фото (vision его разберёт)
        mime = doc.get("mime_type") or ""
        content_type = "photo" if mime.startswith("image/") else "document"
        file_id = doc.get("file_id")
    elif isinstance(msg.get("contact"), dict):
        # кнопка «📱 Compartir mi número» (tg_keyboards.PHONE): для AI — пометка, номер — в
        # media_info (main сохранит в extra_data.contact_phone). Чужой контакт — без номера лида.
        contact = msg["contact"]
        number = str(contact.get("phone_number") or "").strip()
        if number and not number.startswith("+"):
            number = "+" + number
        own = contact.get("user_id") == uid
        text = f"[compartió su número: {number}]" if own and number else "[compartió un contacto]"
        if own and number:
            meta_extra["contact_phone"] = number
    elif not text.strip():
        # стикер, контакт, геолокация и прочее — боту нечего с этим делать
        logger.info("tg: неподдерживаемый тип сообщения от %s — пропуск", uid)
        return None

    if content_type == "text":
        text = text.strip()
        m = _START_RE.match(text)
        if m:
            # «Старт» = лид начал разговор; метка из ссылки t.me/bot?start=<метка> — источник
            text = START_TEXT
            meta_extra["is_start"] = True      # main отвечает без минутного ожидания (debounce)
            if m.group(1):
                meta_extra["start_param"] = m.group(1)[:64]
        elif _COMMAND_RE.match(text):
            logger.info("tg: команда %r от %s — пропуск", text[:32], uid)
            return None
        user_text = text
        media_info = None
        caption_out = None
    else:
        user_text = _MEDIA_PLACEHOLDER[content_type]
        if not file_id:
            logger.warning("tg: медиа %s без file_id (message_id=%r)", content_type,
                           msg.get("message_id"))
        media_info = {"content_uri": (FILE_SCHEME + file_id) if file_id else None,
                      "message_id": msg.get("message_id"), **meta_extra}
        caption_out = caption or None

    if content_type == "text" and meta_extra:
        media_info = dict(meta_extra)

    date = msg.get("date")
    received_at = (datetime.fromtimestamp(date, tz=timezone.utc).isoformat()
                   if isinstance(date, int) else None)
    return NormalizedMessage(
        phone=f"{TG_PREFIX}{uid}",
        chat_id=str(uid),
        channel="telegram",
        content_type=content_type,
        user_text=user_text,
        user_name=_user_name(user),
        # message_id уникален только внутри чата → добавляем chat_id
        external_message_id=f"tg_{uid}_{msg.get('message_id')}",
        received_at=received_at,
        media_info=media_info,
        caption=caption_out,
    )


# ===== Форматирование =====

# Разметка WhatsApp в ответах (*жирный*, ~зачёркнутый~, _курсив_) → HTML Telegram.
# Только внутри одной строки и без пробела у краёв — чтобы не задеть «5 * 3» или ссылки.
_STRIKE_RE = re.compile(r"~(?=\S)([^~\n]*?\S)~")
_BOLD_RE = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]*?\S)\*(?![\w*])")
_ITALIC_RE = re.compile(r"(?<![\w/])_(?=\S)([^_\n]*?\S)_(?![\w/])")


def to_html(text: str) -> str:
    """Текст ответа (разметка WhatsApp) → безопасный HTML для parse_mode=HTML."""
    out = html.escape(text or "", quote=False)
    out = _STRIKE_RE.sub(r"<s>\1</s>", out)
    out = _BOLD_RE.sub(r"<b>\1</b>", out)
    out = _ITALIC_RE.sub(r"<i>\1</i>", out)
    return out


# ===== Отправка =====

async def _call(method: str, payload: dict, timeout: float = 30) -> dict:
    """Вызов Bot API. Бросает при сетевой ошибке или ok=false (текст ошибки Telegram в исключении)."""
    if not settings.tg_lead_bot_token:
        raise RuntimeError("TG_LEAD_BOT_TOKEN не задан")
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(_api_url(method), json=payload)
    except httpx.HTTPError as e:
        # текст исключения httpx может содержать URL с токеном — наружу только тип ошибки
        raise RuntimeError(f"Telegram {method}: сеть ({type(e).__name__})") from None
    try:
        data = r.json()
    except ValueError:
        raise RuntimeError(f"Telegram {method}: не JSON, HTTP {r.status_code}") from None
    if not data.get("ok"):
        # описание ошибки без токена (он только в URL, в исключение не попадает)
        raise RuntimeError(f"Telegram {method}: {data.get('error_code')} {data.get('description')}")
    return data.get("result") or {}


def is_unreachable(exc: Exception) -> bool:
    """Ошибка «лид недоступен навсегда»: заблокировал бота, удалил аккаунт (Telegram 403)."""
    msg = str(exc)
    return ": 403 " in msg or "bot was blocked" in msg or "user is deactivated" in msg


async def send_text(phone: str, text: str, reply_markup: dict | None = None) -> None:
    """Отправить текст лиду (с клавиатурой tg_keyboards, если есть). Бросает при ошибке
    (sender ловит, логирует и алертит)."""
    extra = {"reply_markup": reply_markup} if reply_markup else {}
    try:
        await _call("sendMessage", {"chat_id": chat_id_of(phone), "text": to_html(text),
                                    "parse_mode": "HTML", "link_preview_options": {"is_disabled": False},
                                    **extra})
    except RuntimeError as e:
        # кривой HTML (не должно быть после to_html, но страхуемся) — шлём как есть, без разметки
        if "can't parse entities" not in str(e):
            raise
        logger.warning("tg: разметка не прошла [%s] — шлю без форматирования", phone)
        await _call("sendMessage", {"chat_id": chat_id_of(phone), "text": text, **extra})


_VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm")


def media_kind(url: str) -> str:
    """'video' по расширению ссылки (без query), иначе 'photo'."""
    path = (url or "").split("?", 1)[0].lower()
    return "video" if path.endswith(_VIDEO_EXT) else "photo"


async def send_media(phone: str, url: str) -> None:
    """Отправить фото/видео по публичной ссылке (Telegram сам скачает). Бросает при ошибке."""
    if media_kind(url) == "video":
        await _call("sendVideo", {"chat_id": chat_id_of(phone), "video": url,
                                  "supports_streaming": True}, timeout=120)
    else:
        await _call("sendPhoto", {"chat_id": chat_id_of(phone), "photo": url}, timeout=60)


async def send_typing(phone: str, action: str = "typing") -> None:
    """Показать «печатает…» (держится ~5 секунд). Не бросает: это только косметика."""
    try:
        await _call("sendChatAction", {"chat_id": chat_id_of(phone), "action": action}, timeout=10)
    except Exception as e:
        logger.info("tg: sendChatAction не ушёл [%s]: %s", phone, e)


# ===== Скачивание файлов =====

async def download_file(file_id: str) -> bytes:
    """Скачать файл лида по file_id (getFile → файл). Бросает при ошибке или если файл больше лимита."""
    info = await _call("getFile", {"file_id": file_id})
    size = info.get("file_size")
    if isinstance(size, int) and size > MAX_FILE_BYTES:
        raise ValueError(f"файл слишком большой: {size} байт (лимит {MAX_FILE_BYTES})")
    path = info.get("file_path")
    if not path:
        raise RuntimeError("Telegram getFile: нет file_path")
    url = f"{API_BASE}/file/bot{settings.tg_lead_bot_token}/{path}"
    chunks: list[bytes] = []
    total = 0
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            async with client.stream("GET", url) as r:
                if r.status_code >= 400:
                    raise RuntimeError(f"Telegram file download: HTTP {r.status_code}")
                async for chunk in r.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_FILE_BYTES:
                        raise ValueError(f"файл слишком большой: >{MAX_FILE_BYTES} байт")
                    chunks.append(chunk)
    except httpx.HTTPError as e:
        # исключение httpx содержит URL с токеном — бросаем своё, без ссылки
        raise RuntimeError(f"Telegram file download: сеть ({type(e).__name__})") from None
    return b"".join(chunks)

