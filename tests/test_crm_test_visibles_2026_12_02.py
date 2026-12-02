"""Тестовые, которых в CRM видно (владелица 2026-12-02: Аня и Рита пишут боту — «чтобы в CRM все пришло»)."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

import db


@pytest.mark.asyncio
async def test_visible_testers_not_hidden(monkeypatch):
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset(
        {"tg_1009982311", "tg_6757251513", "tg_7421556718", "wa_5215500000030"})))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={
        db.CRM_TEST_VISIBLES_KEY: '["tg_6757251513", "tg_7421556718"]'}))
    pool = MagicMock()
    pool.execute = AsyncMock(return_value="UPDATE 0")
    monkeypatch.setattr(db, "_get_pool", lambda: pool)
    await db.sync_test_flags()
    hidden = pool.execute.await_args_list[0].args[1]
    assert hidden == ["tg_1009982311", "wa_5215500000030"]
    # из списка скрытых их убирает второй запрос (те, кого нет в списке, — пометку снять)
    assert pool.execute.await_args_list[1].args[1] == hidden


@pytest.mark.asyncio
async def test_broken_json_hides_all(monkeypatch):
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset({"tg_1", "tg_2"})))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={db.CRM_TEST_VISIBLES_KEY: "{oops"}))
    pool = MagicMock()
    pool.execute = AsyncMock(return_value="UPDATE 0")
    monkeypatch.setattr(db, "_get_pool", lambda: pool)
    await db.sync_test_flags()
    assert pool.execute.await_args_list[0].args[1] == ["tg_1", "tg_2"]
