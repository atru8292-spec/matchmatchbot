"""Режим agency_mode='model' (решения владелицы 2026-10-26): объяснение услуги после приветствия её текстом,
«¿es real esto?» без тишины, приветствие без ивента, когда ивент выключен (оба режима), уточнение на общий
вопрос о цене. Модель — заглушка."""
from __future__ import annotations

import pytest

import ai_conversation as rag
import interes
import servicio
from tests.test_agencia_modelo_2026_10_26 import MODEL, TEMPLATES, m, scripted
from tests.test_rag_e2e import Dialog, all_text

REAL = m(["¡Hola! Sí, es real 😊 Ya se han formado alrededor de 180 parejas con nuestra ayuda."], fuentes=["agency_about"])


async def _cadena(monkeypatch, settings, mensajes, replies=None):
    d = Dialog(monkeypatch, settings=settings)
    scripted(monkeypatch, d, replies or {})
    out = []
    for t in mensajes:
        out.append(await d.say(t))
    return d, out


# ───────────────────────── 1. объяснение услуги после приветствия ─────────────────────────

@pytest.mark.asyncio
async def test_hola_busco_pareja_service_explanation_then_anketa(monkeypatch):
    d, (r1, r2, r3) = await _cadena(monkeypatch, MODEL, ["Hola", "Quiero conocer mujeres rusas, busco pareja",
                                                         "Soltero, 36, arquitecto"],
                                    {"Soltero, 36, arquitecto": [m([], paso="fotos")]})
    assert all_text(r2) == [servicio.bienvenida_tras_saludo(), servicio.ANKETA], "её абзацы и анкета дословно"
    assert "Muchas gracias por tu mensaje" not in " ".join(all_text(r2))
    assert d.model_calls == ["Soltero, 36, arquitecto"], "на объяснение услуги модель не вызывается"
    assert all_text(r3) == [servicio.FOTOS]


@pytest.mark.asyncio
async def test_service_explanation_same_as_templates(monkeypatch):
    _, (_, rt) = await _cadena(monkeypatch, TEMPLATES, ["Hola", "Quiero conocer mujeres rusas, busco pareja"])
    _, (_, rm) = await _cadena(monkeypatch, MODEL, ["Hola", "Quiero conocer mujeres rusas, busco pareja"])
    assert all_text(rm) == all_text(rt)


@pytest.mark.asyncio
async def test_service_explanation_never_twice(monkeypatch):
    d, rs = await _cadena(monkeypatch, MODEL, ["Hola", "busco pareja", "y busco pareja seria, eslava"],
                          {"y busco pareja seria, eslava": [m(["Qué bonito, eso es justo lo que hacemos."])]})
    assert servicio.bienvenida_tras_saludo() not in all_text(rs[2])


# ───────────────────────── 2. «¿es real?» без тишины ─────────────────────────

@pytest.mark.parametrize("texto", ["¿es real esto?", "es confiable?", "es en serio?", "son reales?"])
@pytest.mark.asyncio
async def test_es_real_first_message_greeting_and_facts(monkeypatch, texto):
    d, (r,) = await _cadena(monkeypatch, MODEL, [texto], {texto: [REAL]})
    t = all_text(r)
    saludo = all_text((await _cadena(monkeypatch, MODEL, ["Hola"]))[1][0])
    assert r["action"] == "respond" and t[:3] == saludo, "сначала её приветствие дословно"
    assert len(t) == 4 and "180 parejas" in t[3] and "@matchmatchagency" in t[3], "ответ по фактам одним сообщением"
    assert not t[3].lower().startswith(("hola", "¡hola")), "без второго приветствия модели"


@pytest.mark.asyncio
async def test_es_real_mid_conversation_answers(monkeypatch):
    real = m(["Sí, es real 😊 Ya se han formado alrededor de 180 parejas con nuestra ayuda."], fuentes=["agency_about"])
    d, rs = await _cadena(monkeypatch, MODEL, ["Hola", "es real esto?"], {"es real esto?": [real]})
    assert rs[1]["action"] == "respond" and any("180 parejas" in x for x in all_text(rs[1]))


# ───────────────────────── 3. приветствие без ивента ─────────────────────────

@pytest.mark.parametrize("ajustes", [{**MODEL, "event_active": "0"}, {**TEMPLATES, "event_active": "0"},
                                     {**MODEL, "event_date": "2026-01-10"}, {**TEMPLATES, "event_date": "2026-01-10"}])
@pytest.mark.asyncio
async def test_greeting_without_event_sentence(monkeypatch, ajustes):
    _, (r,) = await _cadena(monkeypatch, ajustes, ["Hola"])
    t = all_text(r)
    texto = " ".join(t)
    assert len(t) == 3 and "evento" not in texto and "Halloween" not in texto and "si prefieres" not in texto
    assert t[1].endswith("lo que realmente quieres encontrar."), "читается связно, ничего не висит"
    assert t[2].startswith("La idea no es que conozcas a muchas mujeres")


@pytest.mark.asyncio
async def test_greeting_with_active_event_unchanged(monkeypatch):
    _, (r,) = await _cadena(monkeypatch, MODEL, ["Hola"])
    assert "tenemos nuestro próximo evento en CDMX" in all_text(r)[1] and rag.HALLOWEEN_PHRASE in all_text(r)[1]


# ───────────────────────── 4. общий вопрос о цене ─────────────────────────

@pytest.mark.asyncio
async def test_hola_cuanto_cuesta_clarifies_without_price(monkeypatch):
    d, (r,) = await _cadena(monkeypatch, MODEL, ["Hola, cuánto cuesta?"])
    t = all_text(r)
    assert t[-1] == interes.PREGUNTA_PREFERENCIA and servicio.PRECIO not in t and d.model_calls == []
    assert t[0] == "¡Hola! 🤍", "первый ответ — с её приветствием"


@pytest.mark.asyncio
async def test_after_greeting_generic_price_clarifies(monkeypatch):
    d, (_, r) = await _cadena(monkeypatch, MODEL, ["Hola", "cuánto es?"])
    assert all_text(r) == [interes.PREGUNTA_PREFERENCIA]


@pytest.mark.asyncio
async def test_clarified_service_gets_her_price(monkeypatch):
    d, rs = await _cadena(monkeypatch, MODEL, ["Hola", "precio?", "la búsqueda personalizada"])
    assert all_text(rs[2])[0] == servicio.PRECIO and d.model_calls == []


@pytest.mark.asyncio
async def test_clarified_el_servicio_explanation_price_anketa(monkeypatch):
    d, rs = await _cadena(monkeypatch, MODEL, ["Hola, cuánto cuesta?", "el servicio"])
    assert all_text(rs[1]) == [servicio.bienvenida_tras_saludo(), servicio.PRECIO, servicio.ANKETA]


@pytest.mark.asyncio
async def test_service_price_explicit_her_phrase_then_silence(monkeypatch):
    d, rs = await _cadena(monkeypatch, MODEL, ["cuánto cuesta el servicio?", "y cuánto cuesta el servicio entonces?"])
    assert servicio.PRECIO in all_text(rs[0]) and rs[1]["action"] == "silent" and d.model_calls == []


@pytest.mark.asyncio
async def test_agency_lead_price_no_clarifying(monkeypatch):
    d = Dialog(monkeypatch, lead={"interest": "agency"}, settings=MODEL)
    d._add("anna", "Puedo presentarte personalmente mujeres que seleccione para ti.")
    scripted(monkeypatch, d, {})
    r = await d.say("cuánto cuesta?")
    assert all_text(r)[0] == servicio.PRECIO


@pytest.mark.asyncio
async def test_es_real_first_message_model_fails_greeting_then_te_platico(monkeypatch):
    """Ответ модели не прошёл проверки: её приветствие, затем «Te platico…» и мягкий «ℹ️», не тишина."""
    d, (r,) = await _cadena(monkeypatch, MODEL, ["¿es real esto?"], {"¿es real esto?": [m(["Tenemos 500 mujeres."])]})
    t = all_text(r)
    assert t[0] == "¡Hola! 🤍" and t[-1] == servicio.TE_PLATICO and r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_es_real_templates_unchanged_silence(monkeypatch):
    _, (r,) = await _cadena(monkeypatch, TEMPLATES, ["¿es real esto?"])
    assert r["action"] == "silent"


# ───────────────────────── ревью 2026-10-26 ─────────────────────────

@pytest.mark.asyncio
async def test_after_whatsapp_auto_greeting_no_second_greeting(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    d._add("anna", "¡Hola! Gracias por escribir a Match Match Agency.", meta={"source": "auto_greeting"})
    scripted(monkeypatch, d, {"¿es real esto?": [m(["Sí, es real, ya se han formado alrededor de 180 parejas."],
                                                   fuentes=["agency_about"])]})
    r = await d.say("¿es real esto?")
    assert not any("Soy Anna" in t for t in all_text(r)) and any("180 parejas" in t for t in all_text(r))


@pytest.mark.asyncio
async def test_no_clarifying_when_event_inactive(monkeypatch):
    _, (r,) = await _cadena(monkeypatch, {**MODEL, "event_active": "0"}, ["Hola, cuánto cuesta?"])
    t = all_text(r)
    assert interes.PREGUNTA_PREFERENCIA not in t and servicio.PRECIO in t and t[0] == "¡Hola! 🤍"


@pytest.mark.asyncio
async def test_first_message_service_price_with_greeting(monkeypatch):
    _, (r,) = await _cadena(monkeypatch, MODEL, ["Hola, cuánto cuesta el servicio?"])
    t = all_text(r)
    assert t[0] == "¡Hola! 🤍" and servicio.PRECIO in t


@pytest.mark.parametrize("respuesta", ["¿dónde está la agencia?", "trabajo en una agencia de publicidad", "ambos",
                                       "el evento y la búsqueda"])
@pytest.mark.asyncio
async def test_pending_price_false_positives(monkeypatch, respuesta):
    d, rs = await _cadena(monkeypatch, MODEL, ["Hola", "cuánto cuesta?", respuesta],
                          {respuesta: [m(["Claro 😊"])]})
    assert servicio.PRECIO not in all_text(rs[2])


@pytest.mark.asyncio
async def test_es_real_with_seats_question_still_silent_seats(monkeypatch):
    """«es real» снимает тишину только для себя; «¿quedan lugares?» — тишина, как раньше."""
    _, (_, r) = await _cadena(monkeypatch, MODEL, ["Hola", "¿quedan lugares para el evento?"])
    assert r["action"] == "silent"


@pytest.mark.asyncio
async def test_model_answer_in_greeting_sentence_kept_no_extra_emojis(monkeypatch):
    texto = "¿es real esto?"
    _, (r,) = await _cadena(monkeypatch, MODEL, [texto], {texto: [m(
        ["Hola, sí es real 😊 ya se han formado alrededor de 180 parejas con nuestra ayuda 🙌"], fuentes=["agency_about"])]})
    t = all_text(r)
    assert "180 parejas" in t[3] and not t[3].lower().startswith("hola")
    assert rag.emoji_count(t[3:]) == 0, "эмодзи — только в её приветствии"
