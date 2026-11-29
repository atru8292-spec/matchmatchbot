"""Утренние сводки в Telegram (2026-11-28): Ане и Рите их день, Арине итоги, 1-го числа месяц; раз в день, 8-12."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

import db
import digest
import escalation
from agenda import CDMX

TODAY = date(2026, 12, 3)


def _at(h, d=TODAY):
    return datetime(d.year, d.month, d.day, h, 5, tzinfo=CDMX).astimezone(timezone.utc)


@pytest.fixture
def env(monkeypatch):
    calls = [{"phone": "tg_1", "name": "Juan", "videocall_at": datetime(2026, 12, 3, 10, 0, tzinfo=CDMX),
              "assignee": "Аня", "owner": None},
             {"phone": "tg_2", "name": "Luis", "videocall_at": datetime(2026, 12, 3, 16, 30, tzinfo=CDMX),
              "assignee": "Рита", "owner": None}]
    monkeypatch.setattr(db, "digest_calls", AsyncMock(return_value=calls))

    async def tasks(view, start, end, assignee=None, limit=200):
        if view == "today" and assignee == "Аня":
            return [{"title": "Отправить договор", "lead_name": "Juan", "due_at": None}]
        if view == "overdue" and assignee in ("Аня", None):
            return [{"title": "Перезвонить", "lead_name": "Pedro", "due_at": datetime(2026, 11, 30, 12, tzinfo=CDMX)}]
        return []
    monkeypatch.setattr(db, "list_tasks", tasks)
    monkeypatch.setattr(db, "list_leads_page", AsyncMock(return_value={"leads": [], "total": 2, "waiting": 2}))
    monkeypatch.setattr(db, "photo_review_count", AsyncMock(return_value=1))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=set()))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={}))
    monkeypatch.setattr(db, "digest_totals", AsyncMock(return_value={
        "new": 5, "calls": 2, "won": [{"product": "agency", "n": 1}],
        "money": [{"currency": "USD", "amount": Decimal("3000")}], "sources": [{"code": "instagram", "n": 3}, {"code": "", "n": 2}]}))
    claimed = set()

    async def claim(k, v):
        if k in claimed:
            return False
        claimed.add(k)
        return True
    monkeypatch.setattr(db, "claim_setting", claim)
    sent = []

    async def send(tg_id, text):
        sent.append((tg_id, text))
        return True
    monkeypatch.setattr(escalation, "send_personal", send)
    monkeypatch.setattr(escalation, "notify_error", AsyncMock())
    return sent


@pytest.mark.asyncio
async def test_anya_gets_her_day(env):
    t = await digest.person_text("Аня", TODAY)
    assert t.startswith("☀️ Аня, доброе утро! План на 3 декабря")
    assert "10:00 Juan" in t and "16:30 Luis" not in t                  # звонок Риты — не ей
    # 2026-11-29 (владелица): Ане задачи не нужны — только звонки, ответы, фото и итоги
    assert "Задачи" not in t and "Просрочено" not in t and "Отправить договор" not in t
    assert "Ждут твоего ответа: 2" in t and "Ждут проверки фото или Instagram: 1" in t


@pytest.mark.asyncio
async def test_rita_no_photo_line(env):
    t = await digest.person_text("Рита", TODAY)
    assert "16:30 Luis" in t and "фото" not in t                         # фото проверяет Аня


@pytest.mark.asyncio
async def test_owner_totals(env):
    t = await digest.owner_text(TODAY)
    assert "Итоги за 2 декабря" in t and "Новых лидов: 5" in t and "Звонков было: 2" in t and "Купили: агентство 1" in t
    assert "Пришло денег: $3,000 USD" in t and "Instagram Ани 3" in t and "без ссылки 2" in t


@pytest.mark.asyncio
async def test_run_once_per_day_and_window(env):
    sent = env
    assert await digest.run(_at(7)) == 0                                 # до 8 — рано
    n = await digest.run(_at(8))
    # 2026-11-29: Арине (разработка) сводки нет; Ане — её день и итоги одним сообщением
    assert n == 2 and {s[0] for s in sent} == {6757251513, 7421556718}
    anya = next(t for i, t in sent if i == 6757251513)
    assert "📊 Итоги за" in anya and anya.count("🗂 CRM:") == 1
    assert await digest.run(_at(9)) == 0                                 # второй раз в тот же день — нет
    assert await digest.run(_at(13, date(2026, 12, 4))) == 0             # после 12 не шлем


@pytest.mark.asyncio
async def test_empty_day_no_message(env, monkeypatch):
    monkeypatch.setattr(db, "digest_calls", AsyncMock(return_value=[]))
    monkeypatch.setattr(db, "list_tasks", AsyncMock(return_value=[]))
    monkeypatch.setattr(db, "list_leads_page", AsyncMock(return_value={"leads": [], "total": 0}))
    monkeypatch.setattr(db, "photo_review_count", AsyncMock(return_value=0))
    assert await digest.person_text("Рита", TODAY) is None


@pytest.mark.asyncio
async def test_month_on_first(env):
    sent = env
    await digest.run(_at(8, date(2027, 1, 1)))
    month = [t for _, t in sent if t.startswith("🗓")]
    assert month and month[0].startswith("🗓 Отчет за декабрь готов") and "Лучшие источники: Instagram Ани 3" in month[0]


@pytest.mark.asyncio
async def test_failed_send_retried_next_tick(env, monkeypatch):
    sent = env
    ok = {"v": False}
    reset = []

    async def send(tg_id, text):
        if ok["v"]:
            sent.append((tg_id, text))
        return ok["v"]

    async def set_setting(k, v):
        reset.append(k)
    monkeypatch.setattr(escalation, "send_personal", send)
    monkeypatch.setattr(db, "set_setting", set_setting)
    store = set()

    async def claim(k, v):
        if v == "1" and k in store:
            return False
        store.add(k)
        return True
    monkeypatch.setattr(db, "claim_setting", claim)
    assert await digest.run(_at(8)) == 0 and len(reset) == 2           # Telegram не принял — отметки сняты
    for k in reset:
        store.discard(k)
    ok["v"] = True
    assert await digest.run(_at(9)) == 2


@pytest.mark.asyncio
async def test_empty_morning_no_late_message(env, monkeypatch):
    """В 8:00 у Риты пусто — в 11:00 «доброе утро» уже не приходит, даже если появилась задача."""
    monkeypatch.setattr(db, "digest_calls", AsyncMock(return_value=[]))
    monkeypatch.setattr(db, "list_leads_page", AsyncMock(return_value={"leads": [], "total": 0}))
    sent = env
    await digest.run(_at(8))
    assert not any(tg == 7421556718 for tg, _ in sent)
    monkeypatch.setattr(db, "digest_calls", AsyncMock(return_value=[{"phone": "tg_9", "name": "X",
        "videocall_at": datetime(2026, 12, 3, 15, 0, tzinfo=CDMX), "assignee": "Рита", "owner": None}]))
    await digest.run(_at(11))
    assert not any(tg == 7421556718 for tg, _ in sent)
