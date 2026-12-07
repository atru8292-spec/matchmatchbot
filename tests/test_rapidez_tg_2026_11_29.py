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
        # Telegram: около 2 с (Рита 2026-12-07: «8 seconds… can it be 2 seconds?»)
        assert 1.3 <= sender.compute_delay("hola", tg=True) <= 2.4
        assert 1.3 <= sender.compute_delay(largo, tg=True) <= 2.4
        assert 3.5 <= sender.compute_delay("hola") <= 5.5            # WhatsApp: как было
        assert 9.5 <= sender.compute_delay(largo) <= 11.5


import pytest  # noqa: E402
from unittest.mock import AsyncMock  # noqa: E402

import db  # noqa: E402


@pytest.mark.asyncio
async def test_testers_wait_less(monkeypatch):
    """2026-12-02: тестовым (Аня, Рита) — 8 с, настоящим — 45 с."""
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset({"tg_6757251513"})))
    tester = SimpleNamespace(phone="tg_6757251513", content_type="text")
    lead = SimpleNamespace(phone="tg_123", content_type="photo")
    assert await main._tg_window_lead(tester) == (8.0, 20.0)
    assert await main._tg_window_lead(lead) == (45.0, 120.0)
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(side_effect=RuntimeError("db")))
    assert await main._tg_window_lead(tester) == (45.0, 120.0)        # сбой — обычное ожидание
