"""Алерты и утренние сообщения по-английски тем, у кого в CRM включен EN (2026-12-02). С 2026-12-10 — по нашим
словарям (textos_en), без ИИ: модель не вызывается вообще."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import ai_conversation as rag
import escalation
import post_call
import textos_en
import traduccion as tr
from config import settings

KB = {"inline_keyboard": [[{"text": "Общаться лично", "callback_data": "mb:takeover:tg_1"}],
                          [{"text": "🗂 Открыть в CRM", "url": "https://x/app/?lead=tg_1"}]]}
PARES = [("📞 Созвон назначен", "📞 Call booked"), ("Общаться лично", "Talk myself"),
         ("Открыть в CRM", "Open in CRM"), ("Рита, доброе утро!", "Rita, good morning!")]


@pytest.fixture(autouse=True)
def dic(monkeypatch):
    monkeypatch.setattr(textos_en, "_cache", (sorted(PARES, key=lambda p: -len(p[0])), []))
    boom = AsyncMock(side_effect=AssertionError("ИИ для перевода не зовем"))
    monkeypatch.setattr(rag, "_chat", boom)
    return boom


async def test_translates_text_and_buttons():
    t, kb = await tr.to_english("📞 Созвон назначен, Juan: «hola, sí»", KB)
    assert t == "📞 Call booked, Juan: «hola, sí»"
    assert kb["inline_keyboard"][0][0] == {"text": "Talk myself", "callback_data": "mb:takeover:tg_1"}
    assert kb["inline_keyboard"][1][0] == {"text": "🗂 Open in CRM", "url": "https://x/app/?lead=tg_1"}
    assert KB["inline_keyboard"][0][0]["text"] == "Общаться лично"          # исходные кнопки не испорчены


async def test_missing_phrase_stays_russian_and_logged(caplog):
    t, _ = await tr.to_english("Неизвестная фраза", None)
    assert t == "Неизвестная фраза" and "нет в словаре" in caplog.text


async def test_failure_sends_russian(monkeypatch):
    monkeypatch.setattr(textos_en, "traducir", lambda x: 1 / 0)
    assert await tr.to_english("Привет", KB) == ("Привет", KB)


async def test_only_english_people_get_translation(monkeypatch):
    monkeypatch.setattr(settings, "tg_manager_chat_id", "6757251513,7421556718")
    monkeypatch.setattr(settings, "tg_alerts_chat_id", "1009982311")
    monkeypatch.setattr(post_call, "lang_of", AsyncMock(side_effect=lambda cid: "en" if cid == 7421556718 else "ru"))
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(escalation, "_send_telegram", sent)
    await escalation._send_business_alert("📞 Созвон назначен, Juan: «hola, sí»", KB)
    by_chat = {c.args[1]: c.args[2] for c in sent.await_args_list}
    assert by_chat["6757251513"].startswith("📞 Созвон назначен")
    assert by_chat["7421556718"].startswith("📞 Call booked")


async def test_morning_message_translated(monkeypatch):
    monkeypatch.setattr(post_call, "lang_of", AsyncMock(return_value="en"))
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(escalation, "_send_telegram", sent)
    assert await escalation.send_personal(7421556718, "☀️ Рита, доброе утро!")
    assert sent.await_args.args[2] == "☀️ Rita, good morning!"


async def test_group_chat_not_translated():
    assert await tr.for_chat("-100123", "Привет") == ("Привет", None)


def test_short_word_rule_with_boundaries(monkeypatch):
    import re
    monkeypatch.setattr(textos_en, "_cache", ([], [(re.compile(r"\bлид\b"), "lead")]))
    assert textos_en.traducir("новый лид, нет лида") == "новый lead, нет лида"
