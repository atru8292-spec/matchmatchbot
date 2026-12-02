"""Алерты и утренние сообщения по-английски тем, у кого в CRM включен EN (2026-12-02)."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import ai_conversation as rag
import escalation
import post_call
import traduccion as tr
from config import settings

KB = {"inline_keyboard": [[{"text": "Общаться лично", "callback_data": "mb:takeover:tg_1"}],
                          [{"text": "🗂 Открыть в CRM", "url": "https://x/app/?lead=tg_1"}]]}


@pytest.fixture(autouse=True)
def clean():
    tr._cache.clear()
    tr._down_until = 0.0
    yield
    tr._down_until = 0.0


@pytest.fixture
def model(monkeypatch):
    chat = AsyncMock(return_value={"text": "📞 Call booked, Juan: «hola, sí»", "buttons": ["Talk myself", "🗂 Open in CRM"]})
    monkeypatch.setattr(rag, "_chat", chat)
    monkeypatch.setattr(rag, "_record_daily_cost", AsyncMock())
    return chat


async def test_translates_text_and_buttons(model):
    t, kb = await tr.to_english("📞 Созвон назначен, Juan: «hola, sí»", KB)
    assert t.startswith("📞 Call booked") and "hola, sí" in t
    assert kb["inline_keyboard"][0][0] == {"text": "Talk myself", "callback_data": "mb:takeover:tg_1"}
    assert kb["inline_keyboard"][1][0]["url"] == "https://x/app/?lead=tg_1"
    assert KB["inline_keyboard"][0][0]["text"] == "Общаться лично"          # исходные кнопки не испорчены
    await tr.to_english("📞 Созвон назначен, Juan: «hola, sí»", KB)
    model.assert_awaited_once()                                           # второй раз из кэша


async def test_failure_sends_russian(monkeypatch):
    monkeypatch.setattr(rag, "_chat", AsyncMock(side_effect=RuntimeError("openai 429")))
    assert await tr.to_english("Привет", KB) == ("Привет", KB)


async def test_bad_buttons_keep_russian_labels(monkeypatch):
    monkeypatch.setattr(rag, "_chat", AsyncMock(return_value={"text": "Hi", "buttons": ["only one"]}))
    monkeypatch.setattr(rag, "_record_daily_cost", AsyncMock())
    t, kb = await tr.to_english("Привет", KB)
    assert t == "Hi" and kb["inline_keyboard"][0][0]["text"] == "Общаться лично"


async def test_only_english_people_get_translation(monkeypatch, model):
    monkeypatch.setattr(settings, "tg_manager_chat_id", "6757251513,7421556718")
    monkeypatch.setattr(settings, "tg_alerts_chat_id", "1009982311")
    monkeypatch.setattr(post_call, "lang_of", AsyncMock(side_effect=lambda cid: "en" if cid == 7421556718 else "ru"))
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(escalation, "_send_telegram", sent)
    await escalation._send_business_alert("📞 Созвон назначен, Juan: «hola, sí»", KB)
    by_chat = {c.args[1]: c.args[2] for c in sent.await_args_list}
    assert by_chat["6757251513"].startswith("📞 Созвон назначен")
    assert by_chat["7421556718"].startswith("📞 Call booked")


async def test_morning_message_translated(monkeypatch, model):
    monkeypatch.setattr(post_call, "lang_of", AsyncMock(return_value="en"))
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(escalation, "_send_telegram", sent)
    assert await escalation.send_personal(7421556718, "☀️ Рита, доброе утро!")
    assert sent.await_args.args[2].startswith("📞 Call booked")          # что вернула модель


async def test_group_chat_not_translated(monkeypatch, model):
    assert await tr.for_chat("-100123", "Привет") == ("Привет", None)
    model.assert_not_awaited()


async def test_hanging_openai_does_not_hold_alert(monkeypatch):
    import asyncio
    async def hang(*a, **k):
        await asyncio.sleep(60)
    monkeypatch.setattr(rag, "_chat", hang)
    monkeypatch.setattr(tr, "TIMEOUT_SEC", 0.05)
    tr._down_until = 0.0
    assert await tr.to_english("Привет", None) == ("Привет", None)
    # пока OpenAI лежит, следующие алерты не ждут вовсе
    called = AsyncMock()
    monkeypatch.setattr(rag, "_chat", called)
    assert await tr.to_english("Пока", None) == ("Пока", None)
    called.assert_not_awaited()
    tr._down_until = 0.0
