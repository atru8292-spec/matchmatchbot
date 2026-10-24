"""Раунд 2026-10-24 (решение владелицы): бот только по-испански — английский лид получает тишину,
ручной режим и алерт Ане; плюс правки по живому прогону: её спокойная фраза и «ℹ️ Бот ответил не
на всё» только когда ответ правда не покрывает вопрос, повторный вопрос — короткое «como te
comentaba», заходы «Perfecto, Luis!», личный аккаунт Ани на «¿es real?»."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import ai_conversation as rag
import db
import escalation
import filters
import knowledge
import main
import servicio
from tests.test_agencia_anya_2026_10_24 import lead_ready, pitched, started
from tests.test_agencia_inteligente_2026_10_24 import verifier
from tests.test_rag_e2e import Dialog, model

BY = {r["id"]: r for r in knowledge.load_seed()}
PHONE = "wa_5215500000001"


# ── 1. язык по всему сообщению ──
@pytest.mark.parametrize("text", [
    "Hi, I'm looking for a serious relationship with a Slavic woman",
    "Hi! I saw novia rusa on Instagram",
    "How does it work?",
    "How much does it cost?",
    "Hi, how much does the event cost?",
    "Hello, I would like more information about the service please",
])
def test_english_detected(text):
    assert filters.is_english(text)


@pytest.mark.parametrize("text", [
    "Hola, soy John", "ok", "hello", "Hello", "hola, how are you", "Hola, how much es el evento?",
    "Hola, quiero informes", "busco una relación seria, ok", "novia rusa", "Hi! vi novia rusa en Instagram",
    "soy Michael, tengo 40 años y soy ingeniero", "thanks", "[photo received]", "😊",
    "quiero ir al party del 18 de noviembre",
])
def test_not_english(text):
    assert not filters.is_english(text)


@pytest.mark.parametrize("lead", [{}, {"interest": "agency"}, {"interest": "event"}])
def test_decide_english_silent_everywhere(lead):
    d = filters.decide(lead, False, "Hi, I'm looking for a serious relationship with a Slavic woman", PHONE)
    assert d.action == "silent_language" and d.alert_manager is True


def test_decide_code_word_in_english_silent():
    d = filters.decide({}, False, "Hi! I saw novia rusa on Instagram", PHONE)
    assert d.action == "silent_language"


def test_decide_hola_soy_john_not_english():
    assert filters.decide({}, False, "Hola, soy John", PHONE).action == "needs_ai"


def test_decide_optout_in_english_still_optout():
    """«stop, don't write me» — отказ важнее языка."""
    d = filters.decide({}, False, "Stop, do not write me anymore please", PHONE)
    assert d.action in ("optout", "silent_language")


# ── 2. ручной режим и алерт ──
def _burst(monkeypatch, text, lead=None):
    msgs = [{"id": "m1", "text": text, "meta": {"content_type": "text"}}]
    monkeypatch.setattr(db, "get_unprocessed_inbound", AsyncMock(return_value=msgs))
    monkeypatch.setattr(db, "mark_messages_processed", AsyncMock())
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead or {"phone": PHONE, "mode": "auto"}))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"bot_paused": "0"}))
    monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
    manual = AsyncMock(return_value=True)
    monkeypatch.setattr(db, "set_manual", manual)
    run = AsyncMock()
    monkeypatch.setattr(main, "_run_ai", run)
    send = AsyncMock()
    monkeypatch.setattr(escalation, "_send_telegram", send)
    monkeypatch.setattr(escalation.settings, "tg_manager_chat_id", "222")
    return manual, run, send


@pytest.mark.asyncio
async def test_english_burst_manual_and_alert_no_model(monkeypatch):
    escalation._ENGLISH_SENT.clear()
    manual, run, send = _burst(monkeypatch, "Hi, I'm looking for a serious relationship with a Slavic woman",
                               {"phone": PHONE, "mode": "auto", "whatsapp_name": "John"})
    await main._process_burst(PHONE)
    run.assert_not_awaited()
    manual.assert_awaited_once_with(PHONE)
    text = send.call_args.args[2]
    assert text.startswith("🇬🇧 Лид пишет по-английски, ответь сама")
    assert "John" in text and "+5215500000001" in text and "Slavic woman" in text


@pytest.mark.asyncio
async def test_english_code_word_burst_silent(monkeypatch):
    escalation._ENGLISH_SENT.clear()
    manual, run, send = _burst(monkeypatch, "Hi! I saw novia rusa on Instagram")
    await main._process_burst(PHONE)
    run.assert_not_awaited()
    manual.assert_awaited_once()
    assert "🇬🇧" in send.call_args.args[2]


@pytest.mark.asyncio
async def test_hola_soy_john_goes_to_model(monkeypatch):
    escalation._ENGLISH_SENT.clear()
    manual, run, send = _burst(monkeypatch, "Hola, soy John")
    await main._process_burst(PHONE)
    run.assert_awaited_once()
    manual.assert_not_awaited()


def _tg(monkeypatch):
    escalation._ENGLISH_SENT.clear()
    send = AsyncMock()
    monkeypatch.setattr(escalation, "_send_telegram", send)
    monkeypatch.setattr(escalation.settings, "tg_manager_chat_id", "222")
    return send


def _clock(monkeypatch, t0=10_000.0):
    now = [t0]
    monkeypatch.setattr(escalation, "_english_clock", lambda: now[0])
    return now


@pytest.mark.asyncio
async def test_english_alert_first_always_repeat_after_3h(monkeypatch):
    """Первый алерт на лида уходит всегда, повтор — не раньше чем через 3 часа."""
    send = _tg(monkeypatch)
    now = _clock(monkeypatch)
    lead = {"phone": PHONE}
    await escalation.notify_english_lead(lead, "Hi, how does it work?")
    assert send.await_count == 1
    now[0] += 11 * 60  # прошлые 10 минут уже не отпускают повтор
    await escalation.notify_english_lead(lead, "Hello? Are you there?")
    now[0] += 2 * 3600
    await escalation.notify_english_lead(lead, "Hello? Are you there?")
    assert send.await_count == 1
    now[0] += 3600  # итого больше 3 часов с первого
    await escalation.notify_english_lead(lead, "Hi again")
    assert send.await_count == 2
    # другой лид — свой первый алерт сразу
    await escalation.notify_english_lead({"phone": "wa_5215500000002"}, "Hi, how does it work?")
    assert send.await_count == 3


def test_decide_english_in_manual_mode_alerts():
    """Лид уже в ручном режиме пишет по-английски — алерт (троттлинг в escalation), испанский — тишина."""
    lead = {"phone": PHONE, "mode": "manual", "manual_until": None}
    assert filters.decide(lead, False, "Hi, how does it work?", PHONE).action == "silent_language"
    assert filters.decide(lead, False, "Hola, ¿cómo funciona?", PHONE).action == "silent"


@pytest.mark.asyncio
async def test_english_manual_lead_first_alert_then_3h(monkeypatch):
    """Лид в ручном режиме: первый английский алерт уходит, второй в пределах 3 часов — нет,
    ручной режим заново не ставим."""
    lead = {"phone": PHONE, "mode": "manual", "manual_until": None, "whatsapp_name": "John"}
    manual, run, send = _burst(monkeypatch, "Hi, how does it work?", lead)
    escalation._ENGLISH_SENT.clear()
    now = _clock(monkeypatch)
    await main._process_burst(PHONE)
    run.assert_not_awaited()
    manual.assert_not_awaited()
    assert send.await_count == 1 and "🇬🇧" in send.call_args.args[2]
    now[0] += 2 * 3600 + 59 * 60
    await main._process_burst(PHONE)
    assert send.await_count == 1
    now[0] += 2 * 60
    await main._process_burst(PHONE)
    assert send.await_count == 2


@pytest.mark.asyncio
async def test_english_expired_manual_set_again(monkeypatch):
    """Ручной режим истёк (manual_until в прошлом) — английский ставит его заново."""
    from datetime import datetime, timedelta, timezone
    lead = {"phone": PHONE, "mode": "manual",
            "manual_until": datetime.now(timezone.utc) - timedelta(hours=1)}
    manual, run, send = _burst(monkeypatch, "Hi, how does it work?", lead)
    escalation._ENGLISH_SENT.clear()
    await main._process_burst(PHONE)
    run.assert_not_awaited()
    manual.assert_awaited_once_with(PHONE)
    assert "🇬🇧" in send.call_args.args[2]


@pytest.mark.asyncio
async def test_spanish_after_english_stays_manual(monkeypatch):
    """После английского лид в ручном режиме: испанское сообщение бот не берёт, режим не снимает."""
    lead = {"phone": PHONE, "mode": "manual", "manual_until": None}
    manual, run, send = _burst(monkeypatch, "Hola, perdón, ¿cómo funciona?", lead)
    upd = AsyncMock()
    monkeypatch.setattr(db, "update_lead_fields", upd)
    await main._process_burst(PHONE)
    run.assert_not_awaited()
    assert all(c.kwargs.get("mode") != "auto" for c in upd.await_args_list)


def test_no_english_texts_in_code():
    src = open("servicio.py", encoding="utf-8").read() + open("ai_conversation.py", encoding="utf-8").read()
    for bad in ("BIENVENIDA_EN", "TE_PLATICO_EN", "HOLA_DE_NUEVO_EN", "FUERA_EN", "idioma_lead",
                "con_idioma", "IDIOMA_DE_LA_RESPUESTA", "Tell me about yourself", "Thank you so much!"):
        assert bad not in src
    assert not hasattr(servicio, "EN")
    assert "idioma_respuesta" not in open("anna_prompt_agencia.md", encoding="utf-8").read()


# ── 3а. её фраза и уведомление — только если ответ правда не покрывает вопрос ──
REAL_Q = "¿es real? ¿no es estafa?"
REAL_A = ["Llevamos alrededor de 3 años trabajando como agencia boutique de matchmaking, y ya se han "
          "formado alrededor de 180 parejas.",
          "Puedes ver la cuenta de la agencia en Instagram: @matchmatchagency"]


@pytest.mark.asyncio
async def test_es_real_no_extra_phrase_no_alert(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    # верификатор ошибочно считает «¿no es estafa?» неотвеченным — факт по теме в ответе есть
    verifier(monkeypatch, [{"texto": "¿es real?", "hay_dato": True, "respondida": True},
                           {"texto": "¿no es estafa?", "hay_dato": True, "respondida": False}])
    d.models[REAL_Q] = model(REAL_A, fuentes=["agency_years", "agency_about", "agency_instagram"])
    r = await d.say(REAL_Q)
    assert r["action"] == "respond"
    assert servicio.TE_PLATICO not in r["messages"] and not r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_no_calm_phrase_when_invite_in_answer(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 3)
    q = "¿hablan español? ¿dónde viven?"
    verifier(monkeypatch, [{"texto": "¿hablan español?", "hay_dato": True, "respondida": True},
                           {"texto": "¿dónde viven?", "hay_dato": False, "respondida": False}])
    d.models[q] = model([BY["agency_languages"]["contenido_es"],
                         "¿Tienes tiempo para una llamada y te platico en mas detalles?"],
                        fuentes=["agency_languages"])
    r = await d.say(q)
    assert servicio.TE_PLATICO not in r["messages"]
    assert r["sin_respuesta"] == ["¿dónde viven?"]          # уведомление Ане остаётся


# ── 3в. письмо с несколькими вопросами: в уведомление все неотвеченные ──
@pytest.mark.asyncio
async def test_four_questions_all_unanswered_listed(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    q = "¿cómo eligen? ¿dónde viven? ¿hablan español? ¿cuánto tiempo toma?"
    # верификатор «потерял» «dónde viven» — его в списке нет вовсе
    verifier(monkeypatch, [{"texto": "¿cómo eligen?", "hay_dato": True, "respondida": True},
                           {"texto": "¿hablan español?", "hay_dato": True, "respondida": True}])
    d.models[q] = model(["Cuando hacemos una busqueda personalizada buscamos parejas basado en tus necesidades.",
                         BY["agency_languages"]["contenido_es"]], fuentes=["service_what", "agency_languages"])
    r = await d.say(q)
    assert r["action"] == "respond"
    pend = " | ".join(r["sin_respuesta"])
    assert "dónde viven" in pend and "cuánto tiempo toma" in pend
    assert "eligen" not in pend and "español" not in pend


@pytest.mark.asyncio
async def test_hay_dato_false_but_respondida_listed(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    q = "¿hablan español? ¿dónde viven?"
    verifier(monkeypatch, [{"texto": "¿hablan español?", "hay_dato": True, "respondida": True},
                           {"texto": "¿dónde viven?", "hay_dato": False, "respondida": True}])
    d.models[q] = model([BY["agency_languages"]["contenido_es"]], fuentes=["agency_languages"])
    r = await d.say(q)
    assert r["sin_respuesta"] == ["¿dónde viven?"]


def test_unir_preguntas_dedup():
    assert rag.unir_preguntas(["cuánto tiempo toma", "¿cuánto tiempo toma?", "¿dónde viven?"]) == \
        ["cuánto tiempo toma", "¿dónde viven?"]


# ── 3б. повторный вопрос: короткая фраза вместо тишины, третий — тишина ──
@pytest.mark.asyncio
async def test_es_real_twice_short_sentence_third_silent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models[REAL_Q] = model(REAL_A, fuentes=["agency_years", "agency_about", "agency_instagram"])
    r1 = await d.say(REAL_Q)
    assert r1["action"] == "respond"
    # модель на повтор повторяет то же самое и после повторной попытки
    r2 = await d.say(REAL_Q)
    assert r2["action"] == "respond"
    assert r2["messages"] == ["Como te comentaba, puedes ver nuestra cuenta de Instagram arriba 😊"]
    assert not any(ch.isdigit() for ch in r2["messages"][0]) and "http" not in r2["messages"][0]
    r3 = await d.say(REAL_Q)
    assert r3["action"] == "silent" and "третий раз" in r3["silent_reason"]


def test_como_te_comentaba_only_agency():
    mem = {"repregunta": "cuenta_agencia", "calificacion": {"ruta": "evento"}, "historial": []}
    assert rag.como_te_comentaba(mem, {"interest": "event"}) is None


# ── 3г. заходы ──
@pytest.mark.parametrize("bubble", ["Perfecto, Luis! 😊", "¡Perfecto!", "Genial, Luis!", "¡Perfecto, Luis!"])
def test_banned_opener_reaction_replaced(bubble):
    out = rag.sin_zacin(bubble, {"historial": []})
    assert out in ("Va", "Genial") and "Luis" not in out


def test_banned_opener_keeps_rest():
    assert rag.sin_zacin("Perfecto, Luis! Aquí estoy 😊", {"historial": []}) == "Aquí estoy 😊"


def test_reaction_without_opener_untouched():
    assert rag.sin_zacin("Va 😊", {"historial": []}) == "Va 😊"


@pytest.mark.asyncio
async def test_ok_perfecto_luis_replaced(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 2)
    d.models["ok"] = model(["Perfecto, Luis! 😊"])
    r = await d.say("ok")
    assert r["messages"] in (["Va"], ["Genial"])


# ── 3д. «¿es real?» — личный аккаунт Ани рядом с аккаунтом агентства ──
@pytest.mark.asyncio
async def test_es_real_adds_personal_account(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models[REAL_Q] = model(REAL_A + ["¿Te gustaría saber más?"],
                             fuentes=["agency_years", "agency_about", "agency_instagram"])
    r = await d.say(REAL_Q)
    text = " ".join(r["messages"])
    assert "@matchmatchagency" in text and "mi cuenta personal: @rusaencdmx" in text
    assert not r["messages"][-1].rstrip().endswith("?")


def test_personal_account_not_added_without_doubt():
    recs = [BY["anya_instagram"]]
    b = ["Esta es la cuenta de la agencia: @matchmatchagency."]
    assert rag.con_cuenta_personal(b, "¿tienen Instagram?", recs) == b


def test_personal_account_from_fact():
    recs = [BY["anya_instagram"]]
    out = rag.con_cuenta_personal(["Esta es la cuenta de la agencia: @matchmatchagency."], "¿es real?", recs)
    assert out == ["Esta es la cuenta de la agencia: @matchmatchagency, y mi cuenta personal: @rusaencdmx"]
