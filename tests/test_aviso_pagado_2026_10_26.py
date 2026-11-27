"""Уведомление Ане и Арине, когда оплативший гость ивента пишет, а бот молчит (решение владелицы
2026-10-26), и фраза возврата №42 без «guapo». БД, Telegram и модель — заглушки."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import ai_conversation as rag
import db
import escalation
import main
import pago_recibo
from tests.test_pago_evento_2026_10_26 import event_after_link

PHONE = "wa_5215512345678"


@pytest.fixture
def store(monkeypatch):
    """app_settings в памяти теста (как в БД): переживает «рестарт» процесса."""
    s: dict[str, str] = {}
    monkeypatch.setattr(db, "get_setting", AsyncMock(side_effect=lambda k: s.get(k)))
    monkeypatch.setattr(db, "set_setting", AsyncMock(side_effect=lambda k, v: s.__setitem__(k, v)))
    alert = AsyncMock(); monkeypatch.setattr(escalation, "notify_guest_paid", alert)
    return {"s": s, "alert": alert}


def _key():
    from phones import canonical_phone
    return main.AVISO_PAGADO_PREFIX + canonical_phone(PHONE)


# ───────────────────────── частота ─────────────────────────

@pytest.mark.asyncio
async def test_alert_once_per_3_hours(store):
    await main._aviso_pagado(PHONE, {"phone": PHONE}, "¿a qué hora llego?")
    await main._aviso_pagado(PHONE, {"phone": PHONE}, "¿y el estacionamiento?")
    assert store["alert"].await_count == 1


@pytest.mark.asyncio
async def test_alert_again_after_3_hours(store):
    store["s"][_key()] = (datetime.now(timezone.utc) - timedelta(hours=3, minutes=1)).isoformat()
    await main._aviso_pagado(PHONE, {"phone": PHONE}, "hola")
    assert store["alert"].await_count == 1
    store["s"][_key()] = (datetime.now(timezone.utc) - timedelta(hours=2, minutes=59)).isoformat()
    await main._aviso_pagado(PHONE, {"phone": PHONE}, "hola de nuevo")
    assert store["alert"].await_count == 1


@pytest.mark.asyncio
async def test_restart_does_not_repeat(store):
    """Время в БД, не в памяти процесса: «рестарт» (новый вызов, тот же store) не повторяет."""
    await main._aviso_pagado(PHONE, {"phone": PHONE}, "hola")
    assert store["s"].get(_key()), "время записано в app_settings"
    # у модуля нет своего словаря-памяти: после рестарта решает только запись в БД
    assert not any(isinstance(v, dict) and _key() in v for v in vars(main).values())
    await main._aviso_pagado(PHONE, {"phone": PHONE}, "hola otra vez")
    assert store["alert"].await_count == 1


@pytest.mark.asyncio
async def test_db_failure_no_alert(monkeypatch):
    monkeypatch.setattr(db, "get_setting", AsyncMock(side_effect=RuntimeError("db")))
    alert = AsyncMock(); monkeypatch.setattr(escalation, "notify_guest_paid", alert)
    await main._aviso_pagado(PHONE, {"phone": PHONE}, "hola")
    alert.assert_not_awaited()


# ───────────────────────── когда шлётся ─────────────────────────

@pytest.mark.asyncio
async def test_paid_guest_message_marks_alert(monkeypatch):
    d = event_after_link(monkeypatch)
    d._add("anna", pago_recibo.ACK)
    r = await d.say("¿a qué hora abren?")
    assert r.get("sin_envio") and r.get("aviso_pagado") is True and d.model_calls == []


@pytest.mark.asyncio
async def test_paid_guest_asks_agency_still_alert(monkeypatch):
    d = event_after_link(monkeypatch)
    d._add("anna", pago_recibo.ACK)
    r = await d.say("¿y cómo funciona el servicio personalizado?")
    assert r.get("aviso_pagado") is True and r["messages"] == []


@pytest.mark.asyncio
async def test_unpaid_lead_no_alert(monkeypatch):
    d = event_after_link(monkeypatch)
    d.models["¿a qué hora abren?"] = {"bubbles": ["Empieza a las 8:30 PM."], "accion": "respond", "fuentes": [],
                                      "falta_dato": False, "en_tema": True, "extracted": {},
                                      "paso_extra": {"tipo": None, "texto": ""}}
    r = await d.say("¿a qué hora abren?")
    assert not r.get("aviso_pagado")


@pytest.mark.asyncio
async def test_refund_from_paid_guest_no_second_alert(monkeypatch):
    """Возврат — свой алерт («💸 Возврат»), уведомления «гость написал» нет."""
    d = event_after_link(monkeypatch)
    d._add("anna", pago_recibo.ACK)
    r = await d.say("quiero un reembolso")
    assert r.get("reembolso") and not r.get("aviso_pagado")


@pytest.mark.parametrize("texto", ["¿puedo pagar con transferencia?", "¿se puede a meses?"])
@pytest.mark.asyncio
async def test_payment_method_from_paid_guest_single_alert(monkeypatch, texto):
    """Оплативший спрашивает про способ оплаты — одно уведомление «гость написал», не два алерта."""
    d = event_after_link(monkeypatch)
    d._add("anna", pago_recibo.ACK)
    r = await d.say(texto)
    assert r.get("aviso_pagado") is True and r["action"] == "respond" and not r.get("silent_reason")


@pytest.mark.asyncio
async def test_main_paid_guest_silent_no_manual_alert_once(monkeypatch, store):
    send = AsyncMock(return_value=1); monkeypatch.setattr(main.sender, "send", send)
    upd = AsyncMock(); monkeypatch.setattr(db, "update_lead_fields", upd)
    result = {**rag._result([]), "sin_envio": True, "aviso_pagado": True, "rag_meta": {"fuentes": ["pagado_silencio"]}}
    await main._apply_ai_result(PHONE, {"phone": PHONE, "mode": "auto"}, "¿a qué hora abren?", result)
    await main._apply_ai_result(PHONE, {"phone": PHONE, "mode": "auto"}, "¿y el valet?", result)
    send.assert_not_awaited()
    assert not any(c.kwargs.get("mode") == "manual" for c in upd.await_args_list)
    assert store["alert"].await_count == 1
    assert store["alert"].await_args.args[1] == "¿a qué hora abren?"


@pytest.mark.asyncio
async def test_main_english_from_paid_guest_no_paid_alert(monkeypatch):
    """Английское сообщение — свой алерт (до модели), уведомления «гость написал» нет."""
    aviso = AsyncMock(); monkeypatch.setattr(main, "_aviso_pagado", aviso)
    monkeypatch.setattr(main, "_hand_off_english", AsyncMock())
    msgs = [{"id": "m1", "text": "Hi, what time does it start?", "meta": {"content_type": "text"}}]
    monkeypatch.setattr(db, "get_unprocessed_inbound", AsyncMock(return_value=msgs))
    monkeypatch.setattr(db, "mark_messages_processed", AsyncMock())
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": PHONE, "mode": "auto",
                                                                         "funnel_stage": "event_attended"}))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"bot_paused": "0"}))
    import golive
    monkeypatch.setattr(golive, "live_since", AsyncMock(return_value=None))
    await main._process_burst(PHONE)
    aviso.assert_not_awaited()


def test_alert_text_format():
    import inspect
    src = inspect.getsource(escalation.notify_guest_paid)
    assert "ℹ️ Купил билет на ивент и написал, бот молчит. Ответь ему сам(а)" in src   # этап «Купил билет», 2026-11-27
    assert "lead_action_kb" in src and "also_dev=True" in src and "[:200]" in src


# ───────────────────────── №42 без «guapo» ─────────────────────────

def test_scenario_42_without_guapo():
    d = json.load(open("scenarios_49_final.json", encoding="utf-8"))
    items = d if isinstance(d, list) else d.get("scenarios", d)
    s42 = [s for s in items if s.get("id") == 42][0]
    assert s42["messages"] == ["Déjame revisar tu caso, te respondo pronto 🤍"]
    assert rag.REEMBOLSO_FRASE == "Déjame revisar tu caso, te respondo pronto 🤍"
    assert "guapo" not in json.dumps(s42, ensure_ascii=False)
