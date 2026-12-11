"""Приветствие v2 (правки Ани и Риты 2026-12-11): две ссылки, голос агентства, одно сообщение, кнопки, два смайлика."""
import ai_conversation as rag
import sender
import tg_keyboards as kb
from scripts import patch_greeting_anna_2026_12_11 as v1
from scripts.patch_greeting_anna_v2_2026_12_11 import NEW, OLD, plan


def test_patch_from_v1_and_back():
    assert OLD == v1.NEW
    assert plan(OLD, revert=False) == (NEW, None)
    assert plan(NEW, revert=True) == (OLD, None)
    assert plan(NEW, revert=False) == (None, None)
    assert plan("otro", revert=False)[1]


def test_text_rules():
    assert "instagram.com/rusaencdmx" in NEW and "matchmatchagency.com/es" in NEW
    assert "@" not in NEW and "perfil" not in NEW.lower() and "presentarte personalmente" not in NEW
    b = rag._bubbles_of({"contenido_es": NEW})
    assert len(b) == 1 and kb.is_greeting({"rag_meta": {"fuentes": ["saludo"]}}, b)
    out = sender.un_emoji(b)[0]
    assert "🤍" in out and "💍" in out
