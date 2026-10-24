"""Ветка агентства, раунд по живому прогону 2026-10-24: Instagram с сайта, факт об агентстве
(180 пар, 6,000 женщин), длительность звонка с сайта, счётчик приглашений модели в журнале,
тишина без фактов и проверка уклончивости/полноты, несколько вопросов в одном сообщении,
шаблонные заходы и имя лида, английский, кодовое слово «novia rusa»."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import ai_conversation as rag
import escalation
import filters
import knowledge
import main
import memory
import servicio
from tests.test_agencia_anya_2026_10_24 import AGENCIA, lead_ready, pitched, started
from tests.test_rag_e2e import SETTINGS, Dialog, all_text, model

BY = {r["id"]: r for r in knowledge.load_seed()}


def verifier(monkeypatch, d, preguntas=None, evasiva=False, afirmaciones=None):
    """Заглушка проверяющей модели ветки агентства (полнота и уклончивость)."""
    orig = rag._chat

    async def chat(model_name, system, user, cost, **kw):
        if model_name == rag.CHECK_MODEL:
            return {"afirmaciones": afirmaciones or [], "preguntas": preguntas or [], "evasiva": evasiva}
        return await orig(model_name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)


# ── 1. Instagram ──
def test_instagram_records():
    assert BY["agency_instagram"]["contenido_es"] == "Esta es la cuenta de la agencia: @matchmatchagency."
    assert BY["anya_instagram"]["contenido_es"] == ("Mi cuenta personal, donde subo contenido sobre la cultura "
                                                    "eslava, es @rusaencdmx.")
    assert BY["agency_instagram"]["activo"] and BY["anya_instagram"]["activo"]


@pytest.mark.asyncio
async def test_unknown_nick_blocked(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["¿es real?"] = model(["Nuestro Instagram: @matchmatch.agency"])
    r = await d.say("¿es real?")
    assert "@matchmatch.agency" not in " ".join(r["messages"]) and r["messages"] == [servicio.TE_PLATICO]


# ── 2. Об агентстве ──
def test_agency_about_record():
    t = BY["agency_about"]["contenido_es"]
    assert "180 parejas" in t and "6,000 mujeres" in t and BY["agency_about"]["activo"]
    assert "agency_about" in rag.AGENCY_FACT_IDS and "agency_about" in rag.AGENCY_ONLY_IDS


def test_numbers_only_with_agency_about_in_facts():
    mem = {"settings": SETTINGS, "ya_hecho": memory.ya_hecho([], {}, SETTINGS, None, rag.ai._ahora_cdmx and
                                                             __import__("datetime").datetime.now(
                                                                 __import__("datetime").timezone.utc)),
           "calificacion": {"etapa": "venta", "ruta": "servicio"}, "agencia": True}
    lead = {"name": "Luis", "is_single": True}
    ok = rag.check_reply(["Ya se han formado alrededor de 180 parejas."], mem=mem,
                         fichas=[BY["agency_about"]], lead=lead, user_text="¿cuántas parejas?")
    bad = rag.check_reply(["Ya se han formado alrededor de 180 parejas."], mem=mem,
                          fichas=[BY["service_what"]], lead=lead, user_text="¿cuántas parejas?")
    other = rag.check_reply(["Tenemos 250 parejas."], mem=mem, fichas=[BY["agency_about"]], lead=lead,
                            user_text="¿cuántas parejas?")
    assert ok[1] is None and bad[1] and other[1]


# ── 3. Длительность звонка ──
def test_call_duration_record():
    assert BY["agency_call_duration"]["contenido_es"] == ("Participa en una llamada gratuita de 30 minutos para "
                                                          "compartir tus objetivos y preferencias en una relación.")


@pytest.mark.asyncio
async def test_cuanto_dura_answered(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["¿cuánto dura la llamada?"] = model(
        ["Es una llamada gratuita de 30 minutos para compartir tus objetivos y preferencias en una relación."],
        fuentes=["agency_call_duration"])
    r = await d.say("¿cuánto dura la llamada?")
    assert r["action"] == "respond" and "30 minutos" in r["messages"][0]


# ── 4. Приглашение модели в журнале ──
def test_model_invitation_detected():
    assert servicio.es_invitacion("Si quieres, en la llamada te cuento más 🙂")
    assert servicio.es_invitacion("¿Te gustaría una llamada corta?")
    assert servicio.es_invitacion("Would you like a call?")
    assert not servicio.es_invitacion("La llamada es sin compromiso.")


@pytest.mark.asyncio
async def test_three_model_answers_invite_only_first(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 2)
    flags = []
    orig = rag._chat

    async def chat(model_name, system, user, cost, **kw):
        if model_name != rag.CHECK_MODEL:
            flags.append(user["invite_allowed"])
        return await orig(model_name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)
    respuestas = {"¿y de dónde son las mujeres?": "Son mujeres eslavas.",
                  "¿y son serias?": "Todas buscan una relación seria.",
                  "¿y qué edad tienen?": "Buscan pareja y familia."}
    for q, a in respuestas.items():
        d.models[q] = model([a, "Si quieres lo platicamos en una llamada."], fuentes=["service_origin"])
    outs = [await d.say(q) for q in ("¿y de dónde son las mujeres?", "¿y son serias?", "¿y qué edad tienen?")]
    assert flags == [True, False, False]
    assert any("llamada" in m for m in outs[0]["messages"])
    assert not any("llamada" in m for o in outs[1:] for m in o["messages"])


# ── 5. Нет фактов, уклончивость, гарантии ──
@pytest.mark.parametrize("text", ["¿cuántos matches me garantizan?", "¿me garantizan que voy a encontrar pareja?",
                                  "Do you guarantee results?"])
@pytest.mark.asyncio
async def test_guarantees_silent(monkeypatch, text):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    r = await d.say(text)
    assert r["action"] == "silent" and d.model_calls == []


@pytest.mark.asyncio
async def test_no_facts_silent_via_verifier(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    verifier(monkeypatch, d, preguntas=[{"texto": "¿qué pasa si no me gusta ninguna?", "hay_dato": False,
                                         "respondida": False}])
    r = await d.say("¿qué pasa si no me gusta ninguna?")
    # п. 9: пока Аня не ответила — тишина и Аня, модель не зовём
    assert r["action"] == "silent" and d.model_calls == []


@pytest.mark.asyncio
async def test_evasive_retry_then_silent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    verifier(monkeypatch, d, preguntas=[{"texto": "¿x?", "hay_dato": True, "respondida": False}], evasiva=True)
    d.models["¿y cómo eligen a las mujeres?"] = model(["Es un proceso muy bonito."])
    r = await d.say("¿y cómo eligen a las mujeres?")
    # уклончивый ответ — повторная попытка, потом её спокойная фраза (не тишина)
    assert r["messages"] == [servicio.TE_PLATICO] and len(d.model_calls) == 2


@pytest.mark.asyncio
async def test_price_phrase_outside_price_is_evasive(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    verifier(monkeypatch, d, preguntas=[{"texto": "¿x?", "hay_dato": True, "respondida": True}])
    d.models["¿y cuántas mujeres me presentan?"] = model([servicio.PRECIO])
    r = await d.say("¿y cuántas mujeres me presentan?")
    assert r["action"] == "silent"


@pytest.mark.parametrize("txt", ["Seguro que vas a encontrar pareja.", "Te garantizamos resultados."])
def test_promise_blocked(txt):
    mem = {"settings": SETTINGS, "ya_hecho": {}, "calificacion": {"etapa": "venta", "ruta": "servicio"},
           "agencia": True}
    assert rag.check_reply([txt], mem=mem, fichas=[], lead={}, user_text="x")[1]


# ── 6. Несколько вопросов ──
def test_languages_record():
    assert BY["agency_languages"]["contenido_es"] == ("La mayoría de las mujeres habla inglés y algunas hablan "
                                                      "español, así que buscamos según lo que tú necesitas.")


@pytest.mark.asyncio
async def test_multi_question_partial_alert(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    q = "¿cómo eligen a las mujeres? ¿dónde viven? ¿hablan español?"
    verifier(monkeypatch, d, preguntas=[{"texto": "¿cómo eligen?", "hay_dato": True, "respondida": True},
                                        {"texto": "¿dónde viven?", "hay_dato": False, "respondida": False},
                                        {"texto": "¿hablan español?", "hay_dato": True, "respondida": True}])
    d.models[q] = model([BY["service_what"]["contenido_es"], BY["agency_languages"]["contenido_es"]],
                        fuentes=["service_what", "agency_languages"])
    r = await d.say(q)
    assert r["action"] == "respond" and r["sin_respuesta"] == ["¿dónde viven?"]


@pytest.mark.asyncio
async def test_multi_question_incomplete_retry(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    q = "¿cómo eligen? ¿hablan español?"
    verifier(monkeypatch, d, preguntas=[{"texto": "¿cómo eligen?", "hay_dato": True, "respondida": True},
                                        {"texto": "¿hablan español?", "hay_dato": True, "respondida": False}])
    d.models[q] = model([BY["service_what"]["contenido_es"]], fuentes=["service_what"])
    r = await d.say(q)
    # неполнота не блокирует: ответ уходит, неотвеченное — Ане тихим уведомлением
    assert r["action"] == "respond" and r["sin_respuesta"] == ["¿hablan español?"]
    assert r["messages"][-1] == servicio.TE_PLATICO and len(d.model_calls) == 1


@pytest.mark.asyncio
async def test_partial_alert_sent(monkeypatch):
    send = AsyncMock(return_value=1); monkeypatch.setattr(main.sender, "send", send)
    monkeypatch.setattr(main.db, "set_funnel_stage", AsyncMock())
    monkeypatch.setattr(main.db, "reset_followup_timer", AsyncMock())
    monkeypatch.setattr(main.db, "get_lead_by_phone", AsyncMock(return_value={"mode": "auto"}))
    alert = AsyncMock(); monkeypatch.setattr(escalation, "notify_partial_answer", alert)
    result = rag._result(["x"], sin_respuesta=["¿dónde viven?"], rag_meta={})
    await main._apply_ai_result("wa_5215512345678", {"phone": "wa_5215512345678"}, "q", result)
    alert.assert_awaited_once()
    assert alert.call_args.args[2] == ["¿dónde viven?"]


# ── 7. Шаблоны и имя ──
@pytest.mark.asyncio
async def test_template_openers_dropped(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["¿de dónde son?"] = model(["Claro, entiendo tu duda.", "Son mujeres eslavas.",
                                        "Si tienes alguna otra duda, dime 😊"], fuentes=["service_origin"])
    r = await d.say("¿de dónde son?")
    assert r["messages"] == ["Son mujeres eslavas."]


@pytest.mark.asyncio
async def test_name_not_more_than_once_per_four(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Luis"})), 1)
    d.models["gracias"] = model(["Gracias a ti, Luis 😊"])
    d.models["hola"] = model(["Hola Luis 😊"])
    r1 = await d.say("gracias")
    r2 = await d.say("hola")
    assert "Luis" in r1["messages"][0] and "Luis" not in r2["messages"][0]


# ── 8. Английский ──
def test_interest_slavic_is_service_code_word_is_event():
    assert rag.interes_de("Hi, I'm looking for a serious relationship with a Slavic woman") == "agency"
    assert rag.interes_de("busco una mujer eslava para algo serio") == "agency"
    assert rag.interes_de("quiero ir al evento") == "event"
    assert rag.interes_de("Slavic-Latino Night tickets") == "event"


@pytest.mark.asyncio
async def test_english_lead_service_greeting_in_english(monkeypatch):
    d = Dialog(monkeypatch)
    r = await d.say("Hi, I'm looking for a serious relationship with a Slavic woman")
    assert all_text(r)[0] == servicio.BIENVENIDA_EN and r["rag_estado"]["idioma"] == "en"
    assert d.lead.get("interest") == "agency"


def test_english_not_silenced_in_rag():
    d = filters.decide({}, False, "Hi, how are you? I want to know more about it", "wa_5215500000001",
                       frozenset(), english_ok=True)
    assert d.action == "needs_ai"
    d2 = filters.decide({}, False, "Hi, how are you? I want to know more about it", "wa_5215500000001",
                        frozenset())
    assert d2.action == "silent_language"     # старый режим — как раньше


@pytest.mark.parametrize("text", ["I want a discount", "can I get a refund?", "send me the contract",
                                  "are you a bot?", "how much do I pay before the call?"])
@pytest.mark.asyncio
async def test_english_solo_anya_silent(monkeypatch, text):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    r = await d.say(text)
    assert r["action"] == "silent" and d.model_calls == []


@pytest.mark.parametrize("txt", ["It costs $3,000.", "About 10 thousand dollars.", "The price is 5000 USD."])
def test_english_money_blocked(txt):
    assert rag.suma_no_evento(txt)


# ── 9. Кодовое слово ──
@pytest.mark.parametrize("text", ["Hola, novia rusa", "NOVIA RUSA", "noviarusa", "#NoviaRusa", "novia-rusa",
                                  "I saw novia rusa", "busco mujer eslava, novia rusa"])
def test_code_word_is_event(text):
    assert servicio.es_codigo(text) and rag.interes_de(text) == "event"


@pytest.mark.asyncio
async def test_code_word_first_message_event_greeting(monkeypatch):
    d = Dialog(monkeypatch)
    r = await d.say("Hola, novia rusa")
    assert r["rag_meta"]["fuentes"] == ["greeting_event"] and d.lead.get("interest") == "event"


@pytest.mark.asyncio
async def test_code_word_mid_agency_switches_to_event(monkeypatch):
    d = Dialog(monkeypatch)
    await d.say("Hola, busco conocer una mujer eslava para algo serio")
    assert d.lead["interest"] == "agency"
    r = await d.say("Hola, novia rusa")
    assert d.lead["interest"] == "event"
    t = all_text(r)
    assert "Slavic-Latino Connect Night" in " ".join(t) and not any("Hola, soy Anna" in x for x in t)
    assert r["rag_meta"]["fuentes"] == ["codigo_novia_rusa"]
