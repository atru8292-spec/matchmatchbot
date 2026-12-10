"""Утренние сводки (digest.py) по-английски по словарю textos_en/digest.py, без ИИ (2026-12-10).

Собираем настоящие сообщения digest с примерными данными (0, 1, 2, 5 — все формы числа) и проверяем,
что после перевода не осталось русского и множественное число английское («1 call», «2 calls»).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

import db
import digest
import escalation
import lead_links
import textos_en
from agenda import CDMX
from config import settings
from textos_en import digest as dic

TODAY = date(2026, 12, 3)


def _solo_digest() -> tuple[list, list]:
    """Только словарь сводок: тест не зависит от того, что пишут в соседних словарях."""
    pares = sorted(dic.PARES, key=lambda p: len(p[0]), reverse=True)
    return pares, [(re.compile(rx), rep) for rx, rep in dic.REGLAS]


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(textos_en, "_cache", _solo_digest())
    monkeypatch.setattr(settings, "mini_app_url", "https://crm.example/app")
    monkeypatch.setattr(lead_links, "get_links", AsyncMock(return_value=lead_links.DEFAULTS))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=set()))

    def fill(n: int, *, lead_name: str | None = "Juan"):
        calls = [{"phone": f"tg_{i}", "name": (lead_name if i else None),
                  "videocall_at": datetime(2026, 12, 3, 10 + i, 0, tzinfo=CDMX), "assignee": "Рита", "owner": None}
                 for i in range(n)]
        monkeypatch.setattr(db, "digest_calls", AsyncMock(return_value=calls))

        async def tasks(view, start, end, assignee=None, limit=200):
            if view == "today":
                return [{"title": "Call back about the event", "lead_name": "Luis", "due_at": None}] * n
            return [{"title": "Send the contract", "lead_name": "Pedro",
                     "due_at": datetime(2026, 11, 30, 12, tzinfo=CDMX)}] * n
        monkeypatch.setattr(db, "list_tasks", tasks)
        monkeypatch.setattr(db, "list_leads_page", AsyncMock(return_value={"leads": [], "total": n}))
        monkeypatch.setattr(db, "photo_review_count", AsyncMock(return_value=n))
        monkeypatch.setattr(db, "digest_totals", AsyncMock(return_value={
            "new": n, "calls": n,
            "won": [{"product": "agency", "n": n}, {"product": "event", "n": 2}] if n else [],
            "money": [{"currency": "USD", "amount": Decimal("10000")},
                      {"currency": "MXN", "amount": Decimal("6000")}] if n else [],
            "sources": [{"code": "instagram", "n": 3}, {"code": "site", "n": 1}, {"code": "ads", "n": 2},
                        {"code": "ref", "n": 1}, {"code": "", "n": n}]}))
    return fill


def _en(text: str) -> str:
    out = textos_en.traducir(text)
    assert textos_en.faltan(out) == [], out
    return out


@pytest.mark.parametrize("n", [1, 2, 5])
async def test_rita_morning(env, n):
    env(n)
    t = _en(await digest.person_text("Рита", TODAY))
    assert t.startswith("☀️ Rita, good morning! Plan for December 3")
    assert f"📞 Calls: {n}" in t and "10:00 lead" in t                  # звонок без имени — «lead»
    assert f"✅ Tasks for today: {n}" in t and "• Call back about the event, Luis" in t
    assert f"⏰ Overdue: {n}" in t and "• Send the contract, Pedro (since November 30)" in t
    assert f"💬 Waiting for your reply: {n}" in t
    assert "📸" not in t                                                 # фото проверяет Аня
    assert "🗂 CRM: https://crm.example/app/" in t


async def test_anya_morning_photos(env):
    env(2)
    t = _en(await digest.person_text("Аня", TODAY))
    assert t.startswith("☀️ Anya, good morning! Plan for December 3")
    assert "📸 Photos or Instagram to check: 2" in t and "Tasks" not in t


@pytest.mark.parametrize("n, today_line", [
    (0, "Today: 0 calls, 0 overdue tasks, 0 leads waiting for a reply"),
    (1, "Today: 1 call, 1 overdue task, 1 lead waiting for a reply"),
    (2, "Today: 2 calls, 2 overdue tasks, 2 leads waiting for a reply"),
    (5, "Today: 5 calls, 5 overdue tasks, 5 leads waiting for a reply"),
])
async def test_owner_totals(env, n, today_line):
    env(n)
    t = _en(await digest.owner_text(TODAY))
    assert t.startswith("📊 Summary for December 2")
    assert f"New leads: {n}" in t and f"Calls held: {n}" in t and today_line in t
    if n:
        assert f"Purchases: personalized matchmaking {n}, event 2" in t
        assert "Money received: $10,000 USD, 6,000 pesos" in t
        assert f"Came from: Anya's Instagram 3, Website 1, Ads 2, Referral 1, no link {n}" in t
    else:
        assert "Purchases: 0" in t and "Money received: 0" in t
        assert "Came from: Anya's Instagram 3, Website 1, Ads 2, Referral 1" in t


@pytest.mark.parametrize("month, en", [(1, "December"), (6, "May"), (12, "November")])
async def test_month_report(env, month, en):
    env(5)
    t = _en(await digest.month_text(date(2026 if month > 1 else 2027, month, 1)))
    assert t.startswith(f"🗓 Report for {en} is ready")
    assert "Top sources: Anya's Instagram 3, Website 1, Ads 2" in t
    assert "Full report: https://crm.example/app/?tab=stats" in t


def test_all_month_dates(env):
    for i, (ru, en) in enumerate(zip(dic.MES, dic.MONTHS)):
        assert textos_en.traducir(f"📊 Итоги за {i + 15} {ru}") == f"📊 Summary for {en} {i + 15}"
        assert textos_en.traducir(f"☀️ Рита, доброе утро! План на {i + 1} {ru}") == \
            f"☀️ Rita, good morning! Plan for {en} {i + 1}"


async def test_whole_morning_sent_in_english(env, monkeypatch):
    """Как уходит на самом деле: run() → send_personal → перевод для того, у кого в CRM EN."""
    import post_call
    env(1)
    monkeypatch.setattr(db, "claim_setting", AsyncMock(return_value=True))
    monkeypatch.setattr(post_call, "lang_of", AsyncMock(return_value="en"))
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(escalation, "_send_telegram", sent)
    await digest.run(datetime(2027, 1, 1, 8, 5, tzinfo=CDMX))           # 1-е число: план, итоги и месяц
    texts = [c.args[2] for c in sent.await_args_list]
    assert len(texts) == 3
    for t in texts:
        assert textos_en.faltan(t) == [], t
    assert any(t.startswith("☀️ Rita, good morning!") for t in texts)
    assert any("📊 Summary for December 31" in t for t in texts)
    assert any(t.startswith("🗓 Report for December is ready") for t in texts)


def test_free_text_task_title_stays_russian(env):
    """Название задачи, написанное руками по-русски, словарь не переводит (останется в логе «нет в словаре»)."""
    out = textos_en.traducir("• Перезвонить, Pedro (с 30 ноября)")
    assert out == "• Перезвонить, Pedro (since November 30)"


async def test_with_all_dictionaries(env, monkeypatch):
    """Вместе со словарями других частей (escalation, motivos, manager_bot): их правила не ломают сводку."""
    monkeypatch.setattr(textos_en, "_cache", None)
    env(2)
    for text in (await digest.person_text("Рита", TODAY), await digest.owner_text(TODAY),
                 await digest.month_text(date(2027, 1, 1))):
        assert textos_en.faltan(textos_en.traducir(text)) == []
