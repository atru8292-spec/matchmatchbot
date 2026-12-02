"""Фото, которые бот не принял, не показываются как фото лида (Рита 2026-12-02).

Рита прислала детей, женщину, ребенка и размытое фото: бот каждый раз просил другое
(«Necesito una foto tuya porfa…»), принял только пятое. Но карточка в менеджер-боте
слала альбомом все пять, и выглядело так, будто бот пропустил фото детей.
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import db
import manager_bot as mb

FOTOS = [
    {"storage_url": "u/ninos.jpg", "vision_verdict": "retry"},
    {"storage_url": "u/mujer.jpg", "vision_verdict": "retry"},
    {"storage_url": "u/hombre.jpg", "vision_verdict": "ok"},
]


@pytest.fixture
def card(monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "tg_1"}))
    monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(mb, "format_lead_card", lambda lead, h, w: ("карточка", None))
    calls = {"reply": AsyncMock(), "photo": AsyncMock(), "group": AsyncMock()}
    monkeypatch.setattr(mb, "_reply", calls["reply"])
    monkeypatch.setattr(mb, "_send_photo", calls["photo"])
    monkeypatch.setattr(mb, "_send_media_group", calls["group"])
    return calls


def _texts(card) -> list[str]:
    return [c.args[1] for c in card["reply"].await_args_list]


async def test_rejected_photos_not_shown(card, monkeypatch):
    monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=FOTOS))
    await mb._show_card(1, "tg_1")
    card["photo"].assert_awaited_once_with(1, "u/hombre.jpg")
    card["group"].assert_not_awaited()
    assert any("не принял: 2" in t for t in _texts(card))


async def test_only_rejected_photos_nothing_shown(card, monkeypatch):
    monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=FOTOS[:2]))
    await mb._show_card(1, "tg_1")
    card["photo"].assert_not_awaited()
    card["group"].assert_not_awaited()
    assert any("не принял: 2" in t for t in _texts(card))


async def test_ok_and_manual_shown_as_album(card, monkeypatch):
    fotos = [{"storage_url": "a", "vision_verdict": "ok"},
             {"storage_url": "b", "vision_verdict": "manual"},
             {"storage_url": "c", "vision_verdict": "reject"}]
    monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=fotos))
    await mb._show_card(1, "tg_1")
    card["group"].assert_awaited_once_with(1, ["a", "b"])
    assert _texts(card) == ["карточка", "Еще фото, которые бот не принял: 1. Они в CRM с пометкой «Не подошло»."]


async def test_no_rejected_no_extra_line(card, monkeypatch):
    monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=[{"storage_url": "a", "vision_verdict": "ok"}]))
    await mb._show_card(1, "tg_1")
    assert _texts(card) == ["карточка"]
