"""Приветствие v3 (Аня: без 💍; Рита: абзац про 1:1 и ивенты): одно сообщение, кнопки, один смайлик."""
import ai_conversation as rag
import sender
import tg_keyboards as kb
from scripts import patch_greeting_anna_v2_2026_12_11 as v2
from scripts.patch_greeting_anna_v3_2026_12_11 import NEW, OLD, plan


def test_patch_from_v2_and_back():
    assert OLD == v2.NEW
    assert plan(OLD, revert=False) == (NEW, None)
    assert plan(NEW, revert=True) == (OLD, None)
    assert plan(NEW, revert=False) == (None, None)


def test_text_rules():
    assert "💍" not in NEW and "encuentros individuales (1:1)" in NEW and "hasta 40 mujeres" in NEW
    assert "@" not in NEW and "perfil" not in NEW.lower()
    b = rag._bubbles_of({"contenido_es": NEW})
    assert len(b) == 1 and kb.is_greeting({"rag_meta": {"fuentes": ["saludo"]}}, b)
    assert sender.un_emoji(b)[0] == b[0]                     # один 🤍 — ничего не режется
