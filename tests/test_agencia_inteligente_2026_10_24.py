"""Ветка агентства «умный бот» (решение Арины 2026-10-24): отвечает, а не молчит; тишина и Аня
только там, где можно потерять сделку или навредить. Три ограждения: числа/суммы только из
ФАКТОВ, ники и ссылки только из ФАКТОВ, без обещаний и гарантий."""
from __future__ import annotations

import pytest

import ai_conversation as rag
import knowledge
import servicio
from tests.test_agencia_anya_2026_10_24 import AGENCIA, lead_ready, pitched, started
from tests.test_rag_e2e import Dialog, all_text, model

BY = {r["id"]: r for r in knowledge.load_seed()}


def verifier(monkeypatch, preguntas, evasiva=False):
    orig = rag._chat

    async def chat(m, system, user, cost, **kw):
        if m == rag.CHECK_MODEL:
            return {"afirmaciones": [], "preguntas": preguntas, "evasiva": evasiva}
        return await orig(m, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)


# ── 1. без фактов — ответ + её спокойная фраза + тихое уведомление ──
@pytest.mark.asyncio
async def test_no_facts_answer_plus_calm_phrase(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    verifier(monkeypatch, [{"texto": "¿dónde viven?", "hay_dato": False, "respondida": False}])
    d.models["¿dónde viven?"] = model([], falta_dato=True)
    r = await d.say("¿dónde viven?")
    assert r["action"] == "respond" and r["messages"] == [servicio.TE_PLATICO]
    assert r["sin_respuesta"] == ["dónde viven"]


@pytest.mark.asyncio
async def test_partial_answer_adds_calm_phrase(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    q = "¿hablan español? ¿dónde viven?"
    verifier(monkeypatch, [{"texto": "¿hablan español?", "hay_dato": True, "respondida": True},
                           {"texto": "¿dónde viven?", "hay_dato": False, "respondida": False}])
    d.models[q] = model([BY["agency_languages"]["contenido_es"]], fuentes=["agency_languages"])
    r = await d.say(q)
    assert r["messages"] == [BY["agency_languages"]["contenido_es"], servicio.TE_PLATICO]
    assert r["sin_respuesta"] == ["¿dónde viven?"]


def test_partial_alert_is_info_not_urgent():
    src = open("escalation.py", encoding="utf-8").read()
    assert "ℹ️ Бот ответил не на всё" in src and "⚠️ Бот ответил не на всё" not in src


# ── 2. список тишины ──
@pytest.mark.parametrize("text", ["¿eres un bot?", "¿hablo con un robot?", "Are you a bot?",
                                  "tengo una queja, pésimo servicio", "borra mis fotos por favor",
                                  "voy a demandar", "¿cuántos matches me garantizan?",
                                  "¿qué pasa si no me gusta ninguna?", "¿cuántas mujeres me van a presentar?",
                                  "¿me mandas el contrato?", "¿tengo que pagar antes de la llamada?",
                                  "¿me das un descuento?", "¿hay reembolso?"])
@pytest.mark.asyncio
async def test_danger_list_silent_no_model(monkeypatch, text):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    r = await d.say(text)
    assert r["action"] == "silent" and d.model_calls == []


@pytest.mark.parametrize("text", ["¿es seguro?", "¿tienen reseñas?", "¿qué tipo de mujeres hay?"])
@pytest.mark.asyncio
async def test_general_questions_go_to_model_not_silence(monkeypatch, text):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models[text] = model(["Son mujeres eslavas que buscan una relación seria."], fuentes=["service_origin"])
    r = await d.say(text)
    assert r["action"] == "respond" and d.model_calls


# ── 3. короткие реакции ──
@pytest.mark.asyncio
async def test_ok_no_description_no_invite_no_question(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 2)
    d.models["ok"] = model(["Va 😊", "Cuando hacemos una busqueda personalizada buscamos parejas.",
                            "¿Te gustaría una llamada?"])
    r = await d.say("ok")
    assert r["messages"] == ["Va 😊"]


@pytest.mark.asyncio
async def test_no_se_after_invite_sin_problema(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 0)
    r = await d.say("no sé")
    assert all_text(r) == [servicio.SIN_PROBLEMA] and d.model_calls == []


@pytest.mark.asyncio
async def test_second_hola_hola_de_nuevo(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d.models["hola"] = model(["Hola Luis 😊"])
    r1 = await d.say("hola")
    r2 = await d.say("hola")
    assert r1["messages"] == ["Hola Luis 😊"] and all_text(r2) == [servicio.HOLA_DE_NUEVO]
    r3 = await d.say("hola")
    assert r3.get("sin_envio") or servicio.HOLA_DE_NUEVO not in (r3.get("messages") or [])


@pytest.mark.asyncio
async def test_ok_after_invite_is_acceptance(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 0)
    r = await d.say("ok")
    assert all_text(r) == [servicio.NOMBRE_EMAIL]


# ── 4. повторный вопрос и ссылка ──
@pytest.mark.asyncio
async def test_como_funciona_twice_short_third_silent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    r1 = await d.say("¿cómo funciona?")
    assert all_text(r1)[0] == servicio.COMO_FUNCIONA[0]
    d.models["¿cómo funciona?"] = model(["Como te comentaba, buscamos según tus valores. Mira: https://matchmatchagency.com/es/"])
    r2 = await d.say("¿cómo funciona?")
    assert r2["action"] == "respond" and len(r2["messages"]) == 1 and "http" not in r2["messages"][0]
    r3 = await d.say("¿cómo funciona?")
    assert r3["action"] == "silent"


@pytest.mark.asyncio
async def test_site_link_cut_from_ready_text_if_sent(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    d._add("lead", "¿tienen página?")
    d._add("anna", "aqui puedes verlo en mas detalle: " + servicio.SITE)
    r = await d.say("¿cómo funciona?")
    t = all_text(r)
    assert t[0] == servicio.COMO_FUNCIONA[0] and not any("matchmatchagency.com" in x for x in t)


# ── 5. «¿es real?» ──
def test_agency_years_record():
    assert BY["agency_years"]["contenido_es"] == "Llevamos alrededor de 3 años trabajando como agencia boutique de matchmaking."
    assert "agency_years" in rag.AGENCY_FACT_IDS and BY["agency_years"]["activo"]


@pytest.mark.asyncio
async def test_es_real_answer_years_couples_two_accounts(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    ans = ["Llevamos alrededor de 3 años como agencia boutique de matchmaking y con nuestra ayuda ya se han "
           "formado alrededor de 180 parejas.",
           "Esta es la cuenta de la agencia: @matchmatchagency, y mi cuenta personal es @rusaencdmx."]
    d.models["¿es real? ¿no es estafa?"] = model(ans, fuentes=["agency_years", "agency_about", "agency_instagram",
                                                                "anya_instagram"])
    r = await d.say("¿es real? ¿no es estafa?")
    t = " ".join(r["messages"])
    assert "3 años" in t and "180 parejas" in t and "@matchmatchagency" in t and "@rusaencdmx" in t
    assert not t.rstrip().endswith("?")


# ── 6. национальности ──
@pytest.mark.parametrize("text", ["¿tienen mujeres colombianas?", "¿hay latinas?", "¿son mexicanas?"])
@pytest.mark.asyncio
async def test_nationality_service_origin(monkeypatch, text):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    r = await d.say(text)
    assert all_text(r) == [BY["service_origin"]["contenido_es"]] and d.model_calls == []


# ── 7. английский ──
def test_english_detected_with_code_word():
    assert rag.idioma_lead({}, "Hi! I saw novia rusa on Instagram") == "en"
    assert rag.idioma_lead({}, "Hola, quiero informes") == "es"


@pytest.mark.asyncio
async def test_english_funnel_texts(monkeypatch):
    d = Dialog(monkeypatch)
    r = await d.say("Hi, I'm looking for a serious relationship with a Slavic woman")
    assert all_text(r) == [servicio.BIENVENIDA_EN, servicio.EN[servicio.ANKETA]]
    r = await d.say("How much does it cost?")
    assert all_text(r)[0] == servicio.EN[servicio.PRECIO]


@pytest.mark.asyncio
async def test_english_model_spanish_answer_rejected(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "rag_estado": {"idioma": "en"}})), 1)
    d.models["How does the process work for me?"] = model(["Cuando hacemos una busqueda personalizada buscamos parejas para ti."])
    r = await d.say("How does the process work for me?")
    assert r["messages"] == [servicio.TE_PLATICO_EN]          # испанский ответ не ушёл


@pytest.mark.parametrize("text", ["I want a discount", "send me the contract", "are you a bot?"])
@pytest.mark.asyncio
async def test_english_danger_silent(monkeypatch, text):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())), 1)
    r = await d.say(text)
    assert r["action"] == "silent"


# ── 8. «3,000 mujeres» выключено ──
def test_3000_off():
    assert BY["service_women_3000"]["activo"] is False
