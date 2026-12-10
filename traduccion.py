"""Алерты и утренние сообщения команде на английском тем, у кого в CRM включен EN (владелица 2026-12-02: «да»).

Текст собирается по-русски, как раньше; человеку с EN (post_call.lang_of: переключатель RU/EN в CRM) русские куски
текста и кнопок меняются на английские по нашим словарям (textos_en). Без ИИ и без денег (владелица 2026-12-10;
до этого — gpt-4.1-mini). Испанские слова лида, имена, номера, ссылки, эмодзи и переносы остаются как есть.
Чего нет в словаре — остается по-русски, в лог «перевод: нет в словаре», чтобы дописать.
"""
from __future__ import annotations

import copy
import logging

import textos_en

logger = logging.getLogger("matchmatch.traduccion")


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
    """(текст, кнопки) по-английски по словарям. Сбой — исходные (по-русски): алерт важнее перевода."""
    try:
        t = textos_en.traducir(text)
        labels = [textos_en.traducir(x) for x in _labels(markup)]
        resto = textos_en.faltan(t) + [x for x in labels if textos_en.CIRILICA.search(x)]
        if resto:
            logger.warning("перевод: нет в словаре: %s", " | ".join(resto)[:500])
        return t, _with_labels(markup, labels)
    except Exception:
        logger.exception("перевод алерта: сбой — шлю по-русски")
        return text, markup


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
