"""Бюджет платных тестов (2026-11-26): прогон не стартует, если остатка не хватает."""
from unittest.mock import AsyncMock

import pytest

import db
from scripts import test_budget


@pytest.mark.asyncio
async def test_blocks_over_limit(monkeypatch):
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"test_daily_limit_usd": "1"}))
    monkeypatch.setattr(db, "get_daily_amount", AsyncMock(return_value=0.9))
    with pytest.raises(SystemExit):
        await test_budget.check(0.3)


@pytest.mark.asyncio
async def test_allows_within_limit(monkeypatch):
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={}))          # по умолчанию $1
    monkeypatch.setattr(db, "get_daily_amount", AsyncMock(return_value=0.2))
    await test_budget.check(0.3)


@pytest.mark.asyncio
async def test_bad_limit_falls_back(monkeypatch):
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"test_daily_limit_usd": "abc"}))
    assert await test_budget.limit() == test_budget.DEFAULT_LIMIT
