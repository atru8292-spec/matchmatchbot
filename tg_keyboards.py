"""Кнопки под сообщениями бота в Telegram (решения владелицы 2026-11-26).

Кнопки — подсказка, а не сценарий: разговор ведёт AI. Нажатие кнопки приходит как обычный
текст лида (как если бы он сам это написал), писать своими словами можно всегда.

1. Под приветствием (её сценарий №1, пока есть ближайший ивент) — «El evento / Servicio
   personalizado / Evento y servicio». Подписи подобраны так, что их однозначно узнаёт и код
   (servicio.EVENTO_RE / SERVICIO_RE), и модель.
2. «📱 Compartir mi número» — когда AI в своём сообщении сам просит номер/WhatsApp, а номера у
   нас ещё нет. Telegram отдаёт номер по одной кнопке (request_contact); он сохраняется в
   leads.extra_data.contact_phone (без новой колонки), AI видит «[compartió su número: …]».
3. Лид ответил текстом, а клавиатура осталась открытой — следующим сообщением бота убираем
   (sender.send, любой путь отправки). «Открыта» отмечаем только после успешной отправки.
4. Номер, написанный текстом, берём только если бот перед этим просил номер — иначе дата,
   сумма или цифры из email приняли бы за телефон.

Только для лидов из Telegram (ключ tg_…); WhatsApp не трогаем.
"""
from __future__ import annotations

import re

from phones import is_tg

INTEREST_LABELS = ("🎉 El evento", "💌 Servicio personalizado", "✨ Evento y servicio")
PHONE_LABEL = "📱 Compartir mi número"

INTEREST = {
    "keyboard": [[{"text": INTEREST_LABELS[0]}, {"text": INTEREST_LABELS[1]}],
                 [{"text": INTEREST_LABELS[2]}]],
    "resize_keyboard": True,
    "one_time_keyboard": True,
    "input_field_placeholder": "o escríbeme lo que buscas",
}
PHONE = {
    "keyboard": [[{"text": PHONE_LABEL, "request_contact": True}]],
    "resize_keyboard": True,
    "one_time_keyboard": True,
}
REMOVE = {"remove_keyboard": True}

# AI просит номер: «y tu whatsapp?», «me pasas tu número», «tu teléfono/celular». Только «tu …»:
# «te escribo por whatsapp» — не просьба (ревью 2026-11-26)
_ASKS_PHONE_RE = re.compile(r"\btu\s+(?:whats\s*app|wsp|wa|n[uú]mero|tel[eé]fono|celular|cel)\b", re.IGNORECASE)

# Номер, написанный текстом: 10–13 цифр, можно с +, пробелами, дефисами, скобками
_PHONE_IN_TEXT_RE = re.compile(r"(?<![\w+@.])\+?\d(?:[\s\-().]{0,2}\d){9,12}(?!\d)")

# клавиатура, оставшаяся у лида открытой (в памяти процесса; после рестарта — не страшно:
# лишняя клавиатура просто останется до первого нажатия)
_open: set[str] = set()


def contact_phone(lead: dict | None) -> str | None:
    extra = (lead or {}).get("extra_data") or {}
    return extra.get("contact_phone") if isinstance(extra, dict) else None


def asks_phone(text: str) -> bool:
    return bool(_ASKS_PHONE_RE.search(text or ""))


# До поиска номера вырезаем то, где цифры — не номер: email, ссылки, даты и время (ревью 2026-11-26)
_NOT_PHONE_RE = re.compile(r"\S+@\S+|https?://\S+|www\.\S+|\b\d{4}-\d{1,2}-\d{1,2}\b|"
                           r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b|\b\d{1,2}:\d{2}\b", re.IGNORECASE)


def phone_in_text(text: str) -> str | None:
    """Номер из текста лида («mi whatsapp es 55 1234 5678») — только цифры и ведущий +.
    Вызывающие берут его, только если бот перед этим сам просил номер (asks_phone)."""
    m = _PHONE_IN_TEXT_RE.search(_NOT_PHONE_RE.sub(" ", text or ""))
    if not m:
        return None
    raw = m.group(0)
    digits = re.sub(r"\D", "", raw)
    return ("+" if raw.startswith("+") else "") + digits


# «¿Quieres ir?» под карточкой ивента (guion_evento, 2026-12-07)
SI_IR = {"keyboard": [[{"text": "Sí"}]], "resize_keyboard": True, "one_time_keyboard": True}
# вопрос выбора в её новом приветствии (Рита 2026-12-07): «¿Te interesa… eventos… o… matchmaking personalizado?»
_PREGUNTA_INTERES_RE = re.compile(r"evento.*(?:matchmaking|servicio)|(?:matchmaking|servicio).*evento", re.IGNORECASE)


def is_greeting(result: dict, messages: list[str] | None = None) -> bool:
    """Ответ — её приветствие №1 дословно (агент и режим rag помечают источник). Другие её
    приветствия (greeting_event / greeting_service) кончаются вопросом анкеты — лид уже сказал,
    что ему интересно, кнопки выбора там не к месту (ревью 2026-11-26)."""
    fuentes = (result.get("rag_meta") or {}).get("fuentes") or []
    if "saludo" not in fuentes and "greeting_hola" not in fuentes:
        return False
    texts = [m for m in (messages or []) if isinstance(m, str) and m.strip()]
    return not texts or "?" not in texts[-1] or bool(_PREGUNTA_INTERES_RE.search(texts[-1]))


def for_reply(phone: str, lead: dict | None, result: dict, messages: list[str],
              event_vigente: bool) -> dict | None:
    """Клавиатура к последнему сообщению этого ответа (или None). Состояние не меняет:
    «открыта у лида» отмечает sender после успешной отправки (sent)."""
    if not is_tg(phone):
        return None
    texts = [m for m in messages if isinstance(m, str)]
    if result.get("tg_keyboard") == "si":
        return SI_IR
    # и без ближайшего ивента: «El evento» ведет в лист ожидания (guion_evento, 2026-12-07)
    if is_greeting(result, texts):
        return INTEREST
    if not contact_phone(lead) and any(asks_phone(t) for t in texts):
        return PHONE
    return None


def for_send(phone: str, keyboard: dict | None) -> dict | None:
    """Что прикрепить в sender.send: заданная клавиатура или REMOVE, если у лида осталась
    открытая (любой путь отправки — ответ, напоминание, догон — уберёт её)."""
    if keyboard or not is_tg(phone):
        return keyboard
    return REMOVE if phone in _open else None


def sent(phone: str, keyboard: dict) -> None:
    """Сообщение с клавиатурой реально ушло: REMOVE — закрыта, иначе — открыта."""
    if keyboard is REMOVE:
        _open.discard(phone)
    else:
        _open.add(phone)


def closed(phone: str) -> None:
    """Лид нажал кнопку (one_time_keyboard сама спряталась) — убирать нечего."""
    _open.discard(phone)
