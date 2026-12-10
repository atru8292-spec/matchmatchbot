"""Алерты и утренние сообщения команде на английском тем, у кого в CRM включен EN (владелица 2026-12-02: «да»).

Текст собирается по-русски, как раньше; перед отправкой человеку с EN (post_call.lang_of: переключатель RU/EN в CRM)
переводим текст и подписи кнопок одним запросом к gpt-4.1-mini (около $0.0005 за алерт). Испанские слова лида,
имена, номера, ссылки, эмодзи и переносы строк остаются как есть. Любой сбой — уходит русский текст (алерт важнее
перевода). Один и тот же алерт нескольким людям с EN переводим один раз (кэш в памяти).
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections import OrderedDict

logger = logging.getLogger("matchmatch.traduccion")

MODEL = "gpt-4.1-mini"
_CACHE_MAX = 200
TIMEOUT_SEC = 8           # дольше алерт не ждет: уходит по-русски (ревью 2026-12-02)
COOLDOWN_SEC = 120        # перевод не удался — 2 минуты не пробуем (OpenAI лежит — алерты не тормозим)
_down_until = 0.0
_cache: "OrderedDict[str, tuple[str, list[str]]]" = OrderedDict()

SYSTEM = (
    "You translate notifications that a dating agency's CRM sends to its team in Telegram. Translate the Russian "
    "parts into short, natural English. Keep EXACTLY as they are: Spanish text (the lead's own words and the bot's "
    "messages), names, phone numbers, @usernames, links, dates and times, amounts, emoji, quotes «», line breaks and "
    "the order of lines. Stage and button names: translate their meaning briefly. Do not add or drop anything. "
    # словарь (владелица 2026-12-10: «алерты Рите на английском понятные»): одни и те же слова — одними и теми же
    "Use these terms: подбор / личный подбор / агентство / услуга = personalized matchmaking (the agency's main "
    "paid service, not the event); ивент = event; лид = lead; звонок / созвон = call; ручной режим = manual mode "
    "(a person writes, the bot is silent); вернуть боту = give back to the bot; карточка = lead card; "
    "ведёт = host. Write for a salesperson: plain, short sentences. "
    'Answer JSON: {"text": "...", "buttons": ["...", ...]} with the buttons in the same order.')


def _labels(markup: dict | None) -> list[str]:
    rows = (markup or {}).get("inline_keyboard") or []
    return [b.get("text", "") for row in rows for b in row if isinstance(b, dict)]


def _with_labels(markup: dict | None, labels: list[str]) -> dict | None:
    if not markup or not labels:
        return markup
    out = copy.deepcopy(markup)
    it = iter(labels)
    for row in out.get("inline_keyboard") or []:
        for b in row:
            if isinstance(b, dict):
                b["text"] = next(it, b.get("text", ""))
    return out


async def to_english(text: str, markup: dict | None = None) -> tuple[str, dict | None]:
    """(текст, кнопки) по-английски. Сбой — исходные (по-русски)."""
    labels = _labels(markup)
    key = text + "\x00" + "\x01".join(labels)
    if key in _cache:
        _cache.move_to_end(key)
        t, l = _cache[key]
        return t, _with_labels(markup, l)
    global _down_until
    if time.monotonic() < _down_until:
        return text, markup
    try:
        import ai_conversation as rag
        cost = rag.Cost()
        data = await asyncio.wait_for(rag._chat(MODEL, SYSTEM, {"text": text, "buttons": labels}, cost,
                                                max_tokens=1500, temperature=0, retries=0), TIMEOUT_SEC)
        await rag._record_daily_cost(cost)
        t = data.get("text") if isinstance(data, dict) else None
        l = data.get("buttons") if isinstance(data, dict) else None
        if not isinstance(t, str) or not t.strip():
            raise ValueError("пустой перевод")
        if not isinstance(l, list) or len(l) != len(labels) or not all(isinstance(x, str) and x for x in l):
            l = labels                                  # кнопки не перевелись — оставляем русские, текст все равно EN
    except Exception:
        _down_until = time.monotonic() + COOLDOWN_SEC
        logger.warning("перевод алерта не удался — шлю по-русски, 2 минуты не перевожу", exc_info=True)
        return text, markup
    _cache[key] = (t, l)
    if len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return t, _with_labels(markup, l)


async def for_chat(chat_id: str | int, text: str, markup: dict | None = None) -> tuple[str, dict | None]:
    """Текст и кнопки для этого получателя: EN в CRM — перевод, иначе как есть. Не бросает."""
    try:
        import post_call
        cid = int(str(chat_id))
        if cid <= 0 or await post_call.lang_of(cid) != "en":
            return text, markup
    except Exception:
        return text, markup
    return await to_english(text, markup)
