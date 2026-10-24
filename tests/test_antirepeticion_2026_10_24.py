"""Защита от повторов во всех ветках режима rag (решение Арины 2026-10-24): бот никогда не
повторяется и не переспрашивает; тишина с алертом — только на опасных вопросах."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import ai_conversation as rag
import antirepeticion as ar
import db
import escalation
import filters
import main
import servicio
from tests.test_agencia_anya_2026_10_24 import AGENCIA, lead_ready, pitched, started
from tests.test_rag_e2e import SETTINGS, Dialog, all_text, model


# ── функции ──
@pytest.mark.parametrize("a,b,rep", [
    ("Hola Luis 😊", "hola luis!!", True),
    ("Con nuestra ayuda ya se han formado alrededor de 180 parejas.", "Ya se han formado alrededor de 180 parejas", True),
    ("Cuando hacemos una busqueda personalizada buscamos parejas basado en tus necesidades y deseos",
     "Mira: cuando hacemos una busqueda personalizada buscamos parejas basado en tus necesidades, ok", True),
    ("Son mujeres eslavas.", "La llamada dura 30 minutos.", False)])
def test_es_repeticion(a, b, rep):
    assert ar.es_repeticion(a, [b]) is rep


def test_temas_y_hechos():
    assert "sitio" in ar.hechos_en("aqui puedes verlo: https://matchmatchagency.com/es/")
    assert "precio" in ar.temas_preguntados("¿cuánto cuesta?")
    assert ar.veces_preguntado("cuenta_agencia", ["¿es real?", "ok", "¿no es estafa?"]) == 2


# ── один и тот же вопрос дважды и трижды ──
@pytest.mark.asyncio
async def test_same_question_twice_short_then_third_silent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["¿es real?"] = model(["Esta es la cuenta de la agencia: @matchmatchagency."], fuentes=["agency_instagram"])
    r1 = await d.say("¿es real?")
    assert "@matchmatchagency" in r1["messages"][0]
    seen = []
    orig = rag._chat

    async def chat(m, system, user, cost, **kw):
        if m != rag.CHECK_MODEL:
            seen.append(user.get("repregunta"))
        return await orig(m, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)
    d.models["¿pero sí es real?"] = model(["Como te decía, es una agencia real."])
    r2 = await d.say("¿pero sí es real?")
    assert seen and seen[0] and r2["messages"] and "@matchmatchagency" not in " ".join(r2["messages"])
    r3 = await d.say("¿es real o no?")
    assert r3["action"] == "silent" and "третий раз" in r3["silent_reason"]


@pytest.mark.asyncio
async def test_price_twice_goes_to_model_short_third_silent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    r1 = await d.say("¿cuánto cuesta?")
    assert all_text(r1)[0] == servicio.PRECIO
    d.models["¿pero cuánto cuesta?"] = model(["Como te decía, depende de lo que buscas."])
    r2 = await d.say("¿pero cuánto cuesta?")
    assert r2["action"] == "respond" and servicio.PRECIO not in r2["messages"]
    r3 = await d.say("¿cuánto cuesta entonces?")
    assert r3["action"] == "silent"


# ── анкета одним сообщением → ни один слот не переспрашивается ──
@pytest.mark.asyncio
async def test_no_slot_reask_after_full_anketa(monkeypatch):
    d = started(Dialog(monkeypatch, lead=AGENCIA))
    await d.say("Luis, 35, abogado, soltero")
    await d.say("", photo=True)
    d.models["¿de dónde son?"] = model(["Son mujeres eslavas.", "¿Cuántos años tienes y a qué te dedicas?"],
                                       fuentes=["service_origin"])
    r = await d.say("¿de dónde son?")
    assert not ar.slots_preguntados(" ".join(all_text(r)))


@pytest.mark.asyncio
async def test_model_question_on_filled_slot_cut(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["ok"] = model(["Va 😊 ¿Estás soltero?"])
    r = await d.say("ok")
    assert "soltero" not in " ".join(r["messages"])


# ── «Hola» дважды, второе фото, ссылка сайта второй раз ──
@pytest.mark.asyncio
async def test_hola_twice_no_repeat(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["hola"] = model(["Hola 😊"])
    r1 = await d.say("hola")
    r2 = await d.say("hola")
    assert r1["messages"] == ["Hola 😊"]
    assert r2.get("sin_envio") or "Hola 😊" not in (r2.get("messages") or [])


@pytest.mark.asyncio
async def test_second_photo_no_second_thanks_or_invite(monkeypatch):
    d = started(Dialog(monkeypatch, lead=AGENCIA))
    await d.say("Luis, 35, abogado, soltero")
    r1 = await d.say("", photo=True)
    assert all_text(r1) == [servicio.GRACIAS, servicio.INVITACION]
    d.models["[фото одобрено]"] = model(["😊"])
    r2 = await d.say("", photo=True)
    assert servicio.GRACIAS not in (r2.get("messages") or []) and servicio.INVITACION not in (r2.get("messages") or [])


@pytest.mark.asyncio
async def test_site_link_not_repeated(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["¿cómo trabajan?"] = model([servicio.COMO_FUNCIONA[0], "aqui puedes verlo en mas detalle:\n" + servicio.SITE],
                                        fuentes=["service_what", "agency_site"])
    await d.say("¿cómo trabajan?")
    d.models["¿y las mujeres de dónde son?"] = model(["Son mujeres eslavas.",
                                                      "aqui puedes verlo en mas detalle:\n" + servicio.SITE],
                                                     fuentes=["service_origin", "agency_site"])
    r = await d.say("¿y las mujeres de dónde son?")
    assert not any("matchmatchagency.com" in m for m in r["messages"])


@pytest.mark.asyncio
async def test_full_repeat_after_retry_short_reaction_not_sent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["gracias"] = model(["Con gusto 😊"])
    await d.say("gracias")
    r = await d.say("gracias")
    assert r.get("sin_envio") is True and r["messages"] == []


@pytest.mark.asyncio
async def test_full_repeat_content_silent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    txt = "Son mujeres eslavas que buscan una relación seria, pareja y familia."
    d.models["¿de dónde son?"] = model([txt], fuentes=["service_origin"])
    await d.say("¿de dónde son?")
    d.models["¿y qué buscan?"] = model([txt], fuentes=["service_origin"])
    r = await d.say("¿y qué buscan?")
    assert r["action"] == "silent" and "повтор" in r["silent_reason"]


# ── не больше 3 пузырей ──
def test_bubble_cap():
    assert rag._tope_burbujas(["a", "b", "c", "d"]) == ["a", "b", "c\nd"]


# ── три быстрых сообщения — один ответ ──
@pytest.mark.asyncio
async def test_three_fast_messages_one_reply(monkeypatch):
    msgs = [{"id": f"m{i}", "text": t, "meta": {"content_type": "text"}}
            for i, t in enumerate(["hola", "busco pareja", "¿cómo funciona?"])]
    monkeypatch.setattr(db, "get_unprocessed_inbound", AsyncMock(return_value=msgs))
    monkeypatch.setattr(db, "mark_messages_processed", AsyncMock())
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_1"}))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"bot_paused": "0"}))
    monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
    monkeypatch.setattr(main.reply_mode, "resolve", AsyncMock(return_value="rag"))
    run = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run)
    await main._process_burst("wa_5215500000001")
    run.assert_awaited_once()
    assert run.call_args.args[2] == "hola\nbusco pareja\n¿cómo funciona?"


# ── алерты без дублей ──
@pytest.mark.asyncio
async def test_silent_alert_dedup_10_min(monkeypatch):
    escalation._SILENT_SENT.clear()
    send = AsyncMock(); monkeypatch.setattr(escalation, "_send_telegram", send)
    monkeypatch.setattr(escalation.settings, "tg_manager_chat_id", "222")
    lead = {"phone": "wa_5215500000009"}
    await escalation.notify_bot_silent(lead, "x", "нет проверенных фактов")
    await escalation.notify_bot_silent(lead, "y", "нет проверенных фактов")
    await escalation.notify_bot_silent(lead, "z", "повтор уже сказанного")
    assert send.await_count == 2


@pytest.mark.asyncio
async def test_main_sin_envio_sends_nothing_no_alert(monkeypatch):
    send = AsyncMock(); monkeypatch.setattr(main.sender, "send", send)
    alert = AsyncMock(); monkeypatch.setattr(escalation, "notify_bot_silent", alert)
    err = AsyncMock(); monkeypatch.setattr(escalation, "notify_error", err)
    await main._apply_ai_result("wa_1", {"phone": "wa_1"}, "gracias",
                                rag._result([], sin_envio=True, rag_meta={}))
    send.assert_not_awaited(); alert.assert_not_awaited(); err.assert_not_awaited()


# ── английский и ивент — те же гарантии ──
@pytest.mark.asyncio
async def test_english_repeat_guard(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["Thanks!"] = model(["You're welcome 😊"])
    await d.say("Thanks!")
    r = await d.say("Thanks!")
    assert r.get("sin_envio") or "You're welcome 😊" not in (r.get("messages") or [])


@pytest.mark.asyncio
async def test_event_branch_repeat_guard(monkeypatch):
    d = Dialog(monkeypatch, lead={"name": "Luis", "is_single": True, "interest": "event"})
    d._add("lead", "hola, vi el evento")
    d._add("anna", "Es en Roma Norte, CDMX.")
    d.models["¿y dónde queda?"] = model(["Es en Roma Norte, CDMX."])
    r = await d.say("¿y dónde queda?")
    assert "Es en Roma Norte, CDMX." not in (r.get("messages") or [])


# ── живой прогон 2026-10-24: «hola»/«ok» и повторный вопрос не уходят в тишину ──
def _verifier(monkeypatch, preguntas, evasiva):
    orig = rag._chat

    async def chat(m, system, user, cost, **kw):
        if m == rag.CHECK_MODEL:
            return {"afirmaciones": [], "preguntas": preguntas, "evasiva": evasiva}
        return await orig(m, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)


@pytest.mark.parametrize("text", ["hola", "ok", "😊", "gracias", "no sé"])
@pytest.mark.asyncio
async def test_small_talk_not_evasive(monkeypatch, text):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    _verifier(monkeypatch, [{"texto": text, "hay_dato": False, "respondida": False}], True)
    d.models[text] = model(["Aquí estoy 😊"])
    r = await d.say(text)
    assert r["action"] == "respond" and r["messages"] == ["Aquí estoy 😊"]


@pytest.mark.asyncio
async def test_repregunta_short_answer_not_incomplete(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["¿es real?"] = model(["Esta es la cuenta de la agencia: @matchmatchagency."], fuentes=["agency_instagram"])
    await d.say("¿es real?")
    _verifier(monkeypatch, [{"texto": "¿sí es real?", "hay_dato": True, "respondida": False}], True)
    d.models["¿sí es real?"] = model(["Sí, como te decía, somos una agencia real."])
    r = await d.say("¿sí es real?")
    assert r["action"] == "respond"


@pytest.mark.asyncio
async def test_ok_empty_after_checks_not_sent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["ok"] = model(["Gracias."])
    r = await d.say("ok")
    assert r["action"] == "respond" and r.get("sin_envio") and r["messages"] == []


def test_es_charla():
    assert rag.es_charla("hola") and rag.es_charla("😊") and rag.es_charla("ok") and rag.es_charla("no sé")
    assert not rag.es_charla("¿es real?") and not rag.es_charla("busco pareja seria")
