"""Ивент: тишина после оплаты, возврат кодом (её №42), оплата на месте и способы оплаты
(решения владелицы 2026-10-26). Модель и БД — заглушки."""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

import ai_conversation as rag
import db
import escalation
import main
import pago_recibo
import servicio
from tests.test_agencia_anya_2026_10_24 import lead_ready, pitched, started
from tests.test_rag_e2e import LINK, NOW, SETTINGS, Dialog, all_text, model

EVENT = {"interest": "event", "name": "Jorge", "is_single": True, "age": 45, "profession": "médico",
         "photo_received": True}


def event_after_link(monkeypatch, **lead):
    d = Dialog(monkeypatch, lead={**EVENT, **lead})
    d._add("lead", "novia rusa")
    d._add("anna", "Hola, soy Anna, fundadora de Match Match Agency 🤍")
    d._add("lead", "Jorge, 45, médico, soltero")
    d._add("anna", "Aquí puedes apartar tu lugar: " + LINK)
    return d


# ───────────────────────── 1. тишина после оплаты ─────────────────────────

@pytest.mark.asyncio
async def test_silent_after_screenshot_ack(monkeypatch):
    """Скрин или «ya pagué» → её ACK (main) → дальше бот молчит: без ответа, ручного режима и алерта."""
    d = event_after_link(monkeypatch)
    d._add("lead", "ya pagué\n[photo received]")
    d._add("anna", pago_recibo.ACK)
    r = await d.say("gracias 🙌")
    assert r.get("sin_envio") and r["messages"] == [] and r["action"] == "respond"
    assert d.model_calls == [] and d.lead.get("mode") != "manual"
    r = await d.say("y a qué hora llego?")
    assert r.get("sin_envio") and d.model_calls == []


@pytest.mark.asyncio
async def test_silent_after_anya_confirmation(monkeypatch):
    """Аня подтвердила оплату (стадия event_attended по текущему ивенту) — бот молчит."""
    d = event_after_link(monkeypatch, funnel_stage="event_attended")
    monkeypatch.setattr(db, "get_funnel_events", AsyncMock(return_value=[
        {"to_stage": "event_attended", "changed_at": NOW - timedelta(hours=1), "meta": {}}]))
    r = await d.say("¿dónde es exactamente?")
    assert r.get("sin_envio") and d.model_calls == []


@pytest.mark.asyncio
async def test_past_event_guest_still_answered(monkeypatch):
    """Гость прошлого ивента (стадия event_attended до объявления текущего) — не «оплатил этот»: отвечаем."""
    d = event_after_link(monkeypatch, funnel_stage="event_attended")
    monkeypatch.setattr(db, "get_funnel_events", AsyncMock(return_value=[
        {"to_stage": "event_attended", "changed_at": NOW - timedelta(days=60), "meta": {}}]))
    d.models["¿cuándo es el próximo?"] = model(["Es el 18 de noviembre."])
    r = await d.say("¿cuándo es el próximo?")
    assert not r.get("sin_envio") and d.model_calls == ["¿cuándo es el próximo?"]


@pytest.mark.asyncio
async def test_unpaid_lead_answered_as_before(monkeypatch):
    d = event_after_link(monkeypatch)
    d.models["¿a qué hora empieza?"] = model(["Empieza a las 8:30 PM."])
    r = await d.say("¿a qué hora empieza?")
    assert all_text(r) == ["Empieza a las 8:30 PM."]


@pytest.mark.asyncio
async def test_main_repeat_payment_claim_after_ack_silent(monkeypatch):
    """Повторное «ya pagué» после её ACK — без ответа и без второго алерта."""
    monkeypatch.setattr(main, "_pago_hecho", AsyncMock(return_value=True))
    reply = AsyncMock(); monkeypatch.setattr(main, "_payment_reply", reply)
    msgs = [{"id": "m1", "text": "ya pagué", "meta": {"content_type": "text"}}]
    monkeypatch.setattr(db, "get_unprocessed_inbound", AsyncMock(return_value=msgs))
    monkeypatch.setattr(db, "mark_messages_processed", AsyncMock())
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_5215512345678", "mode": "auto"}))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"bot_paused": "0"}))
    import golive
    monkeypatch.setattr(golive, "live_since", AsyncMock(return_value=None))
    await main._process_burst("wa_5215512345678")
    reply.assert_not_awaited()


# ───────────────────────── 2. возврат ─────────────────────────

REEMBOLSOS = ["quiero un reembolso", "rembolso porfa", "devuélvanme mi dinero", "regresenme mi dinero",
              "quiero mi dinero", "refund", "quiero cancelar mi boleto", "me devuelven el dinero si no voy?",
              "hay devolucion?", "REEMBOLSO YA"]


@pytest.mark.parametrize("texto", REEMBOLSOS)
def test_refund_detected(texto):
    assert rag.es_reembolso(texto)


@pytest.mark.parametrize("texto", ["te devuelvo la llamada", "quiero mi boleto", "me puedes devolver la llamada?"])
def test_not_refund(texto):
    assert not rag.es_reembolso(texto)


@pytest.mark.parametrize("cual", ["evento", "evento_pagado", "agencia"])
@pytest.mark.parametrize("texto", ["devuélvanme mi dinero", "quiero un reembolso"])
@pytest.mark.asyncio
async def test_refund_her_phrase_and_anya(monkeypatch, cual, texto):
    if cual == "agencia":
        d = pitched(started(Dialog(monkeypatch, lead=lead_ready())))
    else:
        d = event_after_link(monkeypatch)
        if cual == "evento_pagado":
            d._add("anna", pago_recibo.ACK)
    r = await d.say(texto)
    assert r["action"] == "escalate" and r.get("reembolso") is True and r["used_scenario_id"] == 42
    assert r["messages"] == [rag.REEMBOLSO_FRASE] and d.model_calls == []


@pytest.mark.asyncio
async def test_refund_text_from_scenario_42(monkeypatch):
    """Фраза берётся из сценария №42 (БД), тем же путём, что дословные сценарии."""
    monkeypatch.setattr(db, "get_scenario_row", AsyncMock(return_value={
        "id": 42, "template_es": "Déjame revisar tu caso, te respondo pronto 🤍", "mode": "bot_then_anna",
        "ai_allowed": True, "blocks_lead": False}))
    d = event_after_link(monkeypatch)
    r = await d.say("quiero mi dinero")
    assert r["messages"] == ["Déjame revisar tu caso, te respondo pronto 🤍"]


@pytest.mark.asyncio
async def test_main_refund_manual_and_alert_anya_arina(monkeypatch):
    send = AsyncMock(return_value=1); monkeypatch.setattr(main.sender, "send", send)
    upd = AsyncMock(); monkeypatch.setattr(db, "update_lead_fields", upd)
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"mode": "auto"}))
    monkeypatch.setattr(db, "get_scenario_title", AsyncMock(return_value="Хочу вернуть деньги"))
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock())
    monkeypatch.setattr(db, "reset_followup_timer", AsyncMock())
    tg = AsyncMock(return_value=1); monkeypatch.setattr(escalation, "_send_business_alert", tg)
    result = rag._result([rag.REEMBOLSO_FRASE], "escalate", used_scenario_id=42, reembolso=True,
                         rag_meta={"fuentes": ["scenario:42"], "literal": True})
    await main._apply_ai_result("wa_5215512345678", {"phone": "wa_5215512345678", "mode": "auto"},
                                "quiero un reembolso", result)
    assert send.call_args.args[1] == [rag.REEMBOLSO_FRASE]
    upd.assert_any_await("wa_5215512345678", mode="manual")
    text = tg.call_args.args[0]
    assert text.startswith("💸 Возврат") and tg.call_args.kwargs.get("also_dev") is True


@pytest.mark.asyncio
async def test_main_paid_claim_with_refund_goes_to_refund(monkeypatch):
    """«ya pagué pero quiero mi dinero» — не оплата, а возврат (дальше rag)."""
    run = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run)
    reply = AsyncMock(); monkeypatch.setattr(main, "_payment_reply", reply)
    monkeypatch.setattr(main, "_recibo_en_rafaga", AsyncMock(return_value=None))
    msgs = [{"id": "m1", "text": "ya pagué pero quiero mi dinero de vuelta", "meta": {"content_type": "text"}}]
    monkeypatch.setattr(db, "get_unprocessed_inbound", AsyncMock(return_value=msgs))
    monkeypatch.setattr(db, "mark_messages_processed", AsyncMock())
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_5215512345678", "mode": "auto"}))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"bot_paused": "0"}))
    import golive
    monkeypatch.setattr(golive, "live_since", AsyncMock(return_value=None))
    await main._process_burst("wa_5215512345678")
    reply.assert_not_awaited()
    run.assert_awaited_once()


# ───────────────────────── 3. оплата на месте и способы оплаты ─────────────────────────

@pytest.mark.parametrize("texto", ["¿puedo pagar en el evento?", "¿pago en la puerta?", "¿se puede en efectivo?"])
@pytest.mark.asyncio
async def test_pay_onsite_direct_answer_with_link(monkeypatch, texto):
    d = event_after_link(monkeypatch)
    inner = rag._chat
    seen = []

    async def chat(model_name, system, user, cost, **kw):
        if model_name == rag.MODEL:
            seen.append(user)
        return await inner(model_name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)
    d.models[texto] = model(["No, en el evento no se puede pagar: el registro y el pago se hacen antes en la página del boleto."])
    r = await d.say(texto)
    assert d.model_calls == [texto], "отвечает модель, не тишина"
    assert "pago_en_evento" in seen[-1]
    assert any(f["id"] == "event_pay_onsite" for f in seen[-1]["fichas"])
    texts = all_text(r)
    assert "no se puede pagar" in texts[0]
    assert texts[-1] == rag.CTA_LINK, "ссылка на страницу билета"


@pytest.mark.parametrize("texto", ["¿puedo pagar con transferencia?", "¿acepta depósito?", "¿puedo pagar en Oxxo?",
                                   "¿se puede a meses?"])
@pytest.mark.asyncio
async def test_other_payment_methods_silent(monkeypatch, texto):
    d = event_after_link(monkeypatch)
    r = await d.say(texto)
    assert r["action"] == "silent" and d.model_calls == []
    assert "Оплата, способ" in rag.silent_alert(r["silent_reason"])


@pytest.mark.parametrize("texto", ["¿cómo compro el boleto?", "¿cómo pago el boleto?"])
@pytest.mark.asyncio
async def test_how_to_buy_gives_ticket_page(monkeypatch, texto):
    d = event_after_link(monkeypatch)
    r = await d.say(texto)
    assert all_text(r)[:2] == [rag.BUY_LINK, rag.BUY_PAGE] and d.model_calls == []


def test_fact_in_seed_and_script_dry():
    import knowledge
    by = {r["id"]: r for r in knowledge.load_seed()}
    assert by["event_pay_onsite"]["contenido_es"].startswith("El pago no se puede hacer en el evento")
    from scripts import add_fact_pago_evento
    assert add_fact_pago_evento.main(["--commit"]) == 2, "только --write, иначе сухой прогон"


# ───────────────────────── напоминание перед ивентом не ломается ─────────────────────────

@pytest.mark.asyncio
async def test_reminder_t_minus_1_still_goes_to_paid_lead(monkeypatch):
    """Тишина после оплаты — только ответы на его сообщения; напоминание T-1 планировщика уходит."""
    from datetime import date, datetime as dt
    import scheduler
    import sender
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(scheduler.settings, "wazzup_token", "test")   # wa_-номер: канал «есть»
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={
        "event_active": "1", "event_date": "2026-11-18", "event_start": "8:30 PM",
        "event_address": "Polanco, CDMX", "event_link": LINK}))
    monkeypatch.setattr(db, "get_scenario_template", AsyncMock(return_value="mañana [hora] [dirección]"))
    monkeypatch.setattr(db, "event_recipients", AsyncMock(return_value=[
        {"phone": "wa_5215512345678", "whatsapp_name": None, "name": "Jorge", "funnel_stage": "event_attended"}]))
    monkeypatch.setattr(db, "event_reminder_sent", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "log_event_reminder", AsyncMock())
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    send = AsyncMock(return_value=1); monkeypatch.setattr(sender, "send", send)
    monkeypatch.setattr(scheduler.actions, "send_event_photos", AsyncMock())
    noon = dt(2026, 11, 17, 12, 0, tzinfo=ZoneInfo("America/Mexico_City"))
    assert await scheduler.run_event_reminders(now=noon) == 1
    send.assert_awaited_once()


# ───────────────────────── по ревью ─────────────────────────

@pytest.mark.parametrize("texto", ["¿cuánto cuesta el boleto del evento?", "quiero comprar mi boleto para el evento",
                                   "¿cómo pago para el evento?", "te veo en la entrada"])
def test_pay_onsite_not_triggered_by_normal_purchase(texto):
    assert not rag._PAGO_EN_EVENTO_RE.search(rag._sin_acento(texto))


@pytest.mark.asyncio
async def test_discount_with_cash_still_silent(monkeypatch):
    d = event_after_link(monkeypatch)
    r = await d.say("¿hay descuento si pago en efectivo?")
    assert r["action"] == "silent" and d.model_calls == []


@pytest.mark.asyncio
async def test_pay_onsite_no_link_when_event_inactive(monkeypatch):
    d = Dialog(monkeypatch, lead=dict(EVENT), settings={**SETTINGS, "event_active": "0"})
    d.models["¿puedo pagar en la puerta?"] = model(["No, en el evento no se puede pagar."])
    r = await d.say("¿puedo pagar en la puerta?")
    assert rag.CTA_LINK not in all_text(r)


@pytest.mark.asyncio
async def test_old_ack_without_event_date_not_silencing(monkeypatch):
    """Без даты объявления ивента ACK старше 45 дней не глушит; свежий — глушит."""
    import memory
    d = event_after_link(monkeypatch)
    monkeypatch.setattr(memory, "_evento_desde", AsyncMock(return_value=None))
    d._add("anna", pago_recibo.ACK)
    d.history[-1]["created_at"] = NOW - timedelta(days=90)
    d.models["¿cuándo es el siguiente evento?"] = model(["Es el 18 de noviembre."])
    r = await d.say("¿cuándo es el siguiente evento?")
    assert not r.get("sin_envio") and d.model_calls
