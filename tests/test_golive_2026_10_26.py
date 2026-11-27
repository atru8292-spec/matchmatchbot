"""Включение бота с границей запуска (решение владелицы 2026-10-26): golive, main, scripts.go_live.

БД, Telegram и модель — заглушки. Граница: 26.10.2026 18:00 UTC."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import db
import escalation
import golive
import main
import memory

LIVE = datetime(2026, 10, 26, 18, 0, tzinfo=timezone.utc)
NOW = LIVE + timedelta(minutes=5)
PHONE = "wa_5215512345678"


def msg(i, text, at, **meta):
    return {"id": i, "text": text, "created_at": NOW,
            "meta": {"content_type": "text", "received_at": at.isoformat(), **meta}}


@pytest.fixture
def burst(monkeypatch):
    """Залп из БД; решение и модель — заглушки. Возврат: (задать сообщения, mark, decide, block)."""
    state = {"msgs": []}
    monkeypatch.setattr(golive, "live_since", AsyncMock(return_value=LIVE))
    monkeypatch.setattr(db, "get_unprocessed_inbound", AsyncMock(side_effect=lambda p: list(state["msgs"])))
    mark = AsyncMock(); monkeypatch.setattr(db, "mark_messages_processed", mark)
    claimed: set = set()

    async def claim(ids):
        mine = {i for i in ids if i not in claimed}
        claimed.update(mine)
        return mine
    claim_mock = AsyncMock(side_effect=claim); monkeypatch.setattr(db, "claim_unprocessed", claim_mock)
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"bot_paused": "0", "stale_inbound_hours": "12"}))
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": PHONE, "mode": "auto"}))
    wl = AsyncMock(return_value=False); monkeypatch.setattr(db, "is_whitelisted", wl)
    monkeypatch.setattr(db, "whitelist_no_alert", AsyncMock(return_value=False))
    block = AsyncMock(); monkeypatch.setattr(db, "block_lead", block)
    handoff = AsyncMock(); monkeypatch.setattr(main, "_hand_off_call_request", handoff)
    apply = AsyncMock(); monkeypatch.setattr(main, "_apply_decision", apply)
    monkeypatch.setattr(main, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: NOW),
                                                          "fromisoformat": datetime.fromisoformat}))
    return {"state": state, "mark": mark, "claim": claim_mock, "apply": apply, "block": block,
            "handoff": handoff, "wl": wl}


def marked(b):
    """Все помеченные обработанными: и обычной пометкой, и атомарным захватом закрываемых."""
    return [i for c in b["mark"].await_args_list + b["claim"].await_args_list for i in c.args[0]]


# ───────────────────────── граница в обработке залпа ─────────────────────────

@pytest.mark.asyncio
async def test_before_boundary_not_processed(burst):
    burst["state"]["msgs"] = [msg(1, "hola, ¿cómo funciona?", LIVE - timedelta(seconds=40))]
    await main._process_burst_impl(PHONE)
    burst["apply"].assert_not_awaited()
    assert marked(burst) == [1]


@pytest.mark.asyncio
async def test_exactly_at_boundary_answers(burst):
    burst["state"]["msgs"] = [msg(1, "hola", LIVE)]
    await main._process_burst_impl(PHONE)
    burst["apply"].assert_awaited_once()


@pytest.mark.asyncio
async def test_after_boundary_answers(burst):
    burst["state"]["msgs"] = [msg(1, "hola", LIVE + timedelta(seconds=30))]
    await main._process_burst_impl(PHONE)
    burst["apply"].assert_awaited_once()
    assert burst["apply"].call_args.args[3] == "hola"


@pytest.mark.asyncio
async def test_series_split_only_new_part_answered(burst):
    """Серия ждала склейки: два сообщения до включения, одно после — ответ только на новое."""
    burst["state"]["msgs"] = [msg(1, "hola", LIVE - timedelta(seconds=90)),
                              msg(2, "¿cuánto cuesta?", LIVE - timedelta(seconds=20)),
                              msg(3, "¿y dónde es?", LIVE + timedelta(seconds=10))]
    await main._process_burst_impl(PHONE)
    assert burst["apply"].call_args.args[3] == "¿y dónde es?"
    assert set(marked(burst)) == {1, 2, 3}


@pytest.mark.asyncio
async def test_whole_series_before_boundary_no_answer(burst):
    burst["state"]["msgs"] = [msg(1, "hola", LIVE - timedelta(seconds=90)),
                              msg(2, "¿cuánto cuesta?", LIVE - timedelta(seconds=20))]
    await main._process_burst_impl(PHONE)
    burst["apply"].assert_not_awaited()


@pytest.mark.asyncio
async def test_optout_before_boundary_still_blocks(burst):
    burst["state"]["msgs"] = [msg(1, "ya no me escribas por favor", LIVE - timedelta(minutes=5))]
    await main._process_burst_impl(PHONE)
    burst["block"].assert_awaited_once()
    burst["apply"].assert_not_awaited()


@pytest.mark.asyncio
async def test_call_request_before_boundary_hands_off(burst):
    burst["state"]["msgs"] = [msg(1, "no me escribas, mejor llámame", LIVE - timedelta(minutes=5))]
    await main._process_burst_impl(PHONE)
    burst["handoff"].assert_awaited_once()
    burst["block"].assert_not_awaited()


@pytest.mark.asyncio
async def test_call_request_before_boundary_whitelist_silent(burst):
    burst["wl"].return_value = True
    burst["state"]["msgs"] = [msg(1, "mejor llámame", LIVE - timedelta(minutes=5))]
    await main._process_burst_impl(PHONE)
    burst["handoff"].assert_not_awaited()


@pytest.mark.asyncio
async def test_whitelist_after_boundary_works_as_before(burst):
    burst["wl"].return_value = True
    burst["state"]["msgs"] = [msg(1, "hola Anya", LIVE + timedelta(minutes=1))]
    await main._process_burst_impl(PHONE)
    decision = burst["apply"].call_args.args[1]
    assert decision.action == "silent_whitelist"


@pytest.mark.asyncio
async def test_bypass_test_number_ignores_boundary(burst, monkeypatch):
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset({"5215512345678", PHONE})))
    burst["state"]["msgs"] = [msg(1, "hola", LIVE - timedelta(minutes=5))]
    await main._process_burst_impl(PHONE)
    burst["apply"].assert_awaited_once()


@pytest.mark.asyncio
async def test_boundary_read_failure_postpones_without_marking(burst, monkeypatch):
    monkeypatch.setattr(golive, "live_since", AsyncMock(side_effect=RuntimeError("db")))
    err = AsyncMock(); monkeypatch.setattr(escalation, "notify_error", err)
    burst["state"]["msgs"] = [msg(1, "hola", LIVE + timedelta(minutes=1))]
    await main._process_burst_impl(PHONE)
    burst["apply"].assert_not_awaited()
    assert marked(burst) == [] and err.await_count == 1


# ───────────────────────── поздняя досылка Wazzup (вебхук) ─────────────────────────

@pytest.mark.asyncio
async def test_late_wazzup_delivery_not_queued(burst, monkeypatch):
    """Wazzup дослал сообщение моложе 12 ч, но до включения: в очередь не ставим, закрываем."""
    from types import SimpleNamespace
    old = LIVE - timedelta(hours=2)
    nm = SimpleNamespace(phone=PHONE, user_name="x", content_type="text", received_at=old.isoformat(),
                         media_info=None, caption=None, external_message_id="e1", user_text="hola")
    monkeypatch.setattr(main, "parse_echo", lambda m: None)
    monkeypatch.setattr(main, "normalize_wazzup_message", lambda m: nm)
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "resolve_lead_phone", AsyncMock(return_value=PHONE))
    monkeypatch.setattr(db, "upsert_lead", AsyncMock())
    monkeypatch.setattr(db, "touch_last_inbound", AsyncMock())
    monkeypatch.setattr(db, "insert_message", AsyncMock(return_value=True))
    burst["state"]["msgs"] = [msg(7, "hola", old)]
    trig = AsyncMock()
    monkeypatch.setattr(main, "debouncer", type("Deb", (), {"trigger": trig})())
    await main._handle_incoming({})
    trig.assert_not_awaited()
    assert marked(burst) == [7]


@pytest.mark.asyncio
async def test_webhook_after_boundary_queued(burst, monkeypatch):
    from types import SimpleNamespace
    nm = SimpleNamespace(phone=PHONE, user_name="x", content_type="text",
                         received_at=(LIVE + timedelta(minutes=1)).isoformat(), media_info=None,
                         caption=None, external_message_id="e2", user_text="hola")
    monkeypatch.setattr(main, "parse_echo", lambda m: None)
    monkeypatch.setattr(main, "normalize_wazzup_message", lambda m: nm)
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "resolve_lead_phone", AsyncMock(return_value=PHONE))
    monkeypatch.setattr(db, "upsert_lead", AsyncMock())
    monkeypatch.setattr(db, "touch_last_inbound", AsyncMock())
    monkeypatch.setattr(db, "insert_message", AsyncMock(return_value=True))
    monkeypatch.setattr(main, "_debounce_window", AsyncMock(return_value=(1.0, 2.0)))
    trig = AsyncMock()
    monkeypatch.setattr(main, "debouncer", type("Deb", (), {"trigger": trig})())
    await main._handle_incoming({})
    trig.assert_awaited_once()


# ───────────────────────── история: только контекст ─────────────────────────

def test_history_marks_messages_before_boundary():
    prior = [{"sender": "lead", "direction": "inbound", "text": "¿cuánto cuesta?",
              "created_at": LIVE - timedelta(days=2)},
             {"sender": "lead", "direction": "inbound", "text": "hola otra vez",
              "created_at": LIVE + timedelta(minutes=1)}]
    h = memory.historial(prior, LIVE)
    msgs = [x for x in h if "texto" in x]
    assert msgs[0].get("solo_contexto") is True and "solo_contexto" not in msgs[1]
    assert not any("solo_contexto" in x for x in memory.historial(prior, None))


@pytest.mark.asyncio
async def test_model_gets_context_only_note(monkeypatch):
    from tests.test_rag_e2e import SETTINGS, Dialog, model
    import ai_conversation as rag
    d = Dialog(monkeypatch, lead={"interest": "event", "name": "Carlos", "is_single": True},
               settings={**SETTINGS, "bot_live_since": "2099-01-01T00:00:00+00:00"})
    d._add("lead", "¿y aceptan tarjeta?")
    seen = []
    inner = rag._chat

    async def chat(model_name, system, user, cost, **kw):
        if model_name == rag.MODEL:
            seen.append(user)
        return await inner(model_name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)
    d.models["¿a qué hora empieza?"] = model(["Empieza a las 8:30 PM."])
    await d.say("¿a qué hora empieza?")
    assert "antes_del_inicio" in seen[-1]
    assert any(h.get("solo_contexto") for h in seen[-1]["historial"])


# ───────────────────────── список Ане и Арине ─────────────────────────

@pytest.fixture
def store(monkeypatch):
    s = {"bot_paused": "0", golive.LIVE_KEY: LIVE.isoformat(),
         golive.FROM_KEY: (LIVE - timedelta(days=6)).isoformat()}
    monkeypatch.setattr(db, "get_settings", AsyncMock(side_effect=lambda keys: {k: s[k] for k in keys if k in s}))

    async def claim(key, value):
        if s.get(key) == value:
            return False
        s[key] = value
        return True
    monkeypatch.setattr(db, "claim_setting", claim)
    monkeypatch.setattr(db, "set_setting", AsyncMock(side_effect=lambda k, v: s.__setitem__(k, v)))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    rows = [{"phone": f"wa_52155000000{i:02d}", "last_in": LIVE - timedelta(days=i % 3, hours=1),
             "n": 2, "manual": i == 0} for i in range(12)]
    monkeypatch.setattr(db, "unanswered_before", AsyncMock(return_value=rows))
    send = AsyncMock(return_value=True); monkeypatch.setattr(escalation, "send_dev", send)
    team = AsyncMock(); monkeypatch.setattr(escalation, "_send_business_alert", team)
    return {"s": s, "send": send, "team": team}


@pytest.mark.asyncio
async def test_list_sent_once(store):
    assert await golive.enviar_lista() is True
    assert await golive.enviar_lista() is False, "рестарт и тик планировщика не повторяют"
    assert store["send"].await_count == 1
    text, kb = store["send"].call_args.args
    store["team"].assert_not_awaited()                     # Ане список не уходит (владелица 2026-11-27)
    assert "12 лид" in text and "ручном режиме: 1" in text
    assert not re.search(r"\d{8,}|wa_", text), "в тексте нет номеров"
    cards = [b for row in kb["inline_keyboard"] for b in row if "callback_data" in b]
    assert len(cards) == 10 and all(not re.search(r"\d{8,}", b["text"]) for b in cards)
    assert kb["inline_keyboard"][-1][0]["text"].startswith("🗂 Остальные 2")


@pytest.mark.asyncio
async def test_list_not_sent_while_paused(store):
    store["s"]["bot_paused"] = "1"
    assert await golive.enviar_lista() is False
    store["send"].assert_not_awaited()


@pytest.mark.asyncio
async def test_list_retry_after_send_failure(store, monkeypatch):
    monkeypatch.setattr(escalation, "notify_error", AsyncMock())
    store["send"].side_effect = RuntimeError("telegram")
    assert await golive.enviar_lista() is False
    store["send"].side_effect = None
    assert await golive.enviar_lista() is True


@pytest.mark.asyncio
async def test_activar_sets_both_in_one_transaction(monkeypatch):
    act = AsyncMock(return_value=True); monkeypatch.setattr(db, "activate_live", act)
    lista = AsyncMock(); monkeypatch.setattr(golive, "enviar_lista", lista)
    assert await golive.activar("test", now=LIVE) == LIVE
    act.assert_awaited_once_with(LIVE.isoformat(), golive.LIVE_KEY, golive.FROM_KEY)
    lista.assert_awaited_once()


@pytest.mark.asyncio
async def test_activar_twice_does_not_move_boundary(monkeypatch):
    """Двойной клик или тумблер и Telegram сразу: второй вызов ничего не меняет и списка не шлёт."""
    act = AsyncMock(side_effect=[True, False]); monkeypatch.setattr(db, "activate_live", act)
    lista = AsyncMock(); monkeypatch.setattr(golive, "enviar_lista", lista)
    assert await golive.activar("a", now=LIVE) == LIVE
    assert await golive.activar("b", now=LIVE + timedelta(seconds=3)) is None
    assert lista.await_count == 1


@pytest.mark.asyncio
async def test_close_twice_handled_once(burst):
    """Вебхук и склейка закрыли одни и те же старые входящие — «позвони мне» обработано один раз."""
    old = [msg(1, "no me escribas, mejor llámame", LIVE - timedelta(minutes=5))]
    await main._close_without_reply(PHONE, old, "до включения бота")
    await main._close_without_reply(PHONE, old, "до включения бота")
    assert burst["handoff"].await_count == 1


@pytest.mark.asyncio
async def test_list_send_failure_detected_without_exception(store, monkeypatch):
    """send_dev не бросает: не дошло (False) — флаг снят, следующий тик повторит."""
    monkeypatch.setattr(escalation, "notify_error", AsyncMock())
    store["send"].return_value = False
    assert await golive.enviar_lista() is False
    assert store["s"][golive.DIGEST_KEY] == ""
    store["send"].return_value = True
    assert await golive.enviar_lista() is True


# ───────────────────────── scripts/go_live.py ─────────────────────────

@pytest.mark.asyncio
async def test_go_live_dry_run_writes_nothing(store, monkeypatch, capsys):
    from scripts import go_live
    store["s"]["bot_paused"] = "1"
    monkeypatch.setattr(db, "init_pool", AsyncMock())
    monkeypatch.setattr(db, "close_pool", AsyncMock())
    monkeypatch.setattr(db, "setting_updated_at", AsyncMock(return_value=LIVE - timedelta(days=3)))
    atomic = AsyncMock(); monkeypatch.setattr(db, "set_settings_atomic", atomic)
    claim = AsyncMock(); monkeypatch.setattr(db, "claim_setting", claim)
    assert await go_live.main([]) == 0
    atomic.assert_not_awaited(); claim.assert_not_awaited(); store["send"].assert_not_awaited()
    db.set_setting.assert_not_awaited()
    out = capsys.readouterr().out
    assert "в список: 12 лид(ов)" in out and "Сухой прогон" in out
    assert not re.search(r"\d{10,}|wa_", out), "без номеров"


@pytest.mark.asyncio
async def test_go_live_commit_when_already_live_does_nothing(store, monkeypatch):
    from scripts import go_live
    monkeypatch.setattr(db, "init_pool", AsyncMock())
    monkeypatch.setattr(db, "close_pool", AsyncMock())
    act = AsyncMock(); monkeypatch.setattr(golive, "activar", act)
    assert await go_live.main(["--commit"]) == 1
    act.assert_not_awaited()
