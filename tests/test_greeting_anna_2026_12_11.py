"""Приветствие Ани одним сообщением, два смайлика, кнопки выбора под ним (2026-12-11)."""
import ai_conversation as rag
import sender
import tg_keyboards as kb
from scripts.patch_greeting_anna_2026_12_11 import NEW, OLD, plan


def test_patch_applies_reverts_and_refuses_unknown():
    assert plan(OLD, revert=False) == (NEW, None)
    assert plan(NEW, revert=True) == (OLD, None)
    assert plan(NEW, revert=False) == (None, None)
    assert plan("otro texto", revert=False)[1]


def test_one_message_with_buttons():
    bubbles = rag._bubbles_of({"contenido_es": NEW})
    assert len(bubbles) == 1
    assert kb.is_greeting({"rag_meta": {"fuentes": ["saludo"]}}, bubbles)
    assert "perfil" not in NEW.lower() and "@" not in NEW          # «@» в Telegram — ссылка на Telegram-аккаунт


def test_greeting_keeps_two_emojis_rest_of_reply_none():
    out = sender.un_emoji([NEW, "otra cosa 😊"])
    assert "🤍" in out[0] and "💍" in out[0]
    assert out[1] == "otra cosa"
    assert sender.un_emoji([NEW.replace("💍", "💍 🎉")])[0].count("🎉") == 0       # третий — нет


def test_other_messages_still_one_emoji():
    assert sender.un_emoji(["hola 🤍 que tal 😊"]) == ["hola 🤍 que tal"]
