"""Telegram отвечает быстрее (владелица 2026-11-29: «очень долго отвечает», «давай 45»): ожидание после текста и
фото 45 с (было 60 и 90), «печатает» 1.5-5.5 с на пузырь (было 3.5-11.5). WhatsApp — как было (антибан)."""
from __future__ import annotations

from types import SimpleNamespace

import main
import sender


def test_tg_windows():
    assert main._tg_window("text") == (45.0, 120.0)
    assert main._tg_window(None) == (45.0, 120.0)
    assert main._tg_window("photo") == (45.0, 120.0)


def test_buttons_still_quick():
    nm = SimpleNamespace(channel="telegram", media_info={"is_start": True}, user_text="/start")
    assert main._tg_no_more_coming(nm)


def test_tg_typing_shorter_whatsapp_same():
    largo = "x" * 400
    for _ in range(50):
        assert 1.5 <= sender.compute_delay("hola", tg=True) <= 2.5
        assert 4.5 <= sender.compute_delay(largo, tg=True) <= 5.5
        assert 3.5 <= sender.compute_delay("hola") <= 5.5            # WhatsApp: как было
        assert 9.5 <= sender.compute_delay(largo) <= 11.5
