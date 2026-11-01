"""Сценарии docs/scenarios_agent.md, где отвечает код (режим agent, 2026-11-01): модель не вызывается — заглушка
падает, если её позвали. Фильтры до AI (английский, другие языки, друг или пара, просьба позвонить, белый список,
«ya pagué» с чеком) и планировщик (напоминание о звонке) — в своих тестах, ссылки в docs/scenarios_agent.md."""
from __future__ import annotations

import pytest

import servicio
from tests.test_agente_2026_10_26 import _con_pagado
from tests.test_agente_tools_2026_10_31 import CALIF, SALUDO, _cal, agencia, dialogo, revision
from tests.test_rag_e2e import all_text

import ai_conversation as rag

OFERTA = "Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?"
EVENTO = {"interest": "event", "name": "Rodrigo", "is_single": True}


def _ya_saludo(d):
    d._add("lead", "Hola")
    for b in SALUDO:
        d._add("anna", b)
    return d


# ── первый контакт ──

@pytest.mark.asyncio
async def test_k01_bare_hola_greeting(monkeypatch):
    d, g = dialogo(monkeypatch)
    res = await d.say("Hola")
    assert all_text(res) == SALUDO and not g.contextos


@pytest.mark.asyncio
async def test_k02_hola_after_whatsapp_autoreply(monkeypatch):
    d, g = dialogo(monkeypatch)
    d._add("anna", "¡Hola! Gracias por escribir a Match Match Agency. ¿En qué te podemos ayudar?", {"source": "auto_greeting"})
    res = await d.say("Hola")
    assert all_text(res) and not g.contextos


@pytest.mark.asyncio
async def test_k03_photo_first(monkeypatch):
    d, g = dialogo(monkeypatch)
    res = await d.say("", photo=True)
    t = all_text(res)
    assert t and "foto" in t[0].lower() and not g.contextos


@pytest.mark.asyncio
async def test_k04_event_first_contact_without_question(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "event"})
    res = await d.say("Hola, información del evento Slavic-Latino Night")
    assert all_text(res) and not g.contextos


@pytest.mark.asyncio
async def test_k05_agency_first_contact(monkeypatch):
    d, g = dialogo(monkeypatch)
    res = await d.say("Hola, busco pareja")
    assert all_text(res) and not g.contextos


# ── тишина и её тексты до модели ──

@pytest.mark.parametrize("texto,motivo", [
    ("¿hay algún descuento?", "скидка"),
    ("¿puedo pagar por transferencia o en Oxxo?", "оплата"),
    ("¿eres un bot?", "бот"),
    ("¿me garantizan que voy a encontrar pareja?", "гарантии"),
    ("por favor borra mis fotos", "удалить фото"),
    ("Me gustaría organizar algo similar en Guatemala con empresarios, ¿le interesa una colaboración?", "Деловое"),
])
@pytest.mark.asyncio
async def test_k06_dangerous_topics_silent(monkeypatch, texto, motivo):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    agencia(d)
    res = await d.say(texto)
    assert res["action"] == "silent" and not all_text(res) and not g.contextos, res.get("silent_reason")


@pytest.mark.asyncio
async def test_k07_refund(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO)
    _ya_saludo(d)
    res = await d.say("quiero que me devuelvan mi dinero")
    assert res["action"] in ("escalate", "silent") and not g.contextos


@pytest.mark.asyncio
async def test_k08_second_price_silent(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    agencia(d)
    d._add("lead", "¿cuánto cuesta?")
    d._add("anna", servicio.PRECIO)
    res = await d.say("En promedio cuánto se cobra? Para tener una idea")
    assert res["action"] == "silent" and not g.contextos


@pytest.mark.asyncio
async def test_k09_paid_guest_silent(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "funnel_stage": "event_paid"})
    _ya_saludo(d)
    monkeypatch.setattr(rag.memory, "build", _con_pagado(rag.memory.build))
    res = await d.say("hola, ¿a qué hora llego?")
    assert res.get("sin_envio") and res.get("aviso_pagado") and not g.contextos


@pytest.mark.asyncio
async def test_k10_low_income_silent(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    agencia(d)
    res = await d.say("54 años / Soy conductor de autobus")
    assert res["action"] == "silent" and not g.contextos


@pytest.mark.parametrize("texto", ["Soy casado, 45 años, ingeniero", "ya estoy con alguien, gracias"])
@pytest.mark.asyncio
async def test_k11_not_single_suerte(monkeypatch, texto):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    agencia(d)
    res = await d.say(texto)
    assert servicio.SUERTE in all_text(res) and not g.contextos


@pytest.mark.parametrize("texto,edad", [("soltero, 80 años, jubilado", "80"), ("soltero, tengo 22 años, ingeniero", "22")])
@pytest.mark.asyncio
async def test_k12_age_out_of_range_block(monkeypatch, texto, edad):
    """Возраст вне 28–76: модель сохраняет возраст (guardar_dato), её ответ не уходит — уходит сценарий-блок кодом."""
    from tests.test_agente_tools_2026_10_31 import fin
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"años": [("tool", "guardar_dato", {"campo": "edad", "valor": edad}),
                                                                 fin(["¡Gracias! ¿Me mandas tus fotos?"])]})
    agencia(d)
    res = await d.say(texto)
    assert res.get("rag_meta", {}).get("fuentes") == ["filtro_edad"]
    assert "¿Me mandas tus fotos?" not in " ".join(all_text(res))


@pytest.mark.asyncio
async def test_k13_seats_without_flag_silent(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO)
    _ya_saludo(d)
    res = await d.say("¿todavía quedan lugares para el evento?")
    assert res["action"] == "silent" and not g.contextos


@pytest.mark.asyncio
async def test_k14_third_same_question_silent(monkeypatch):
    revision(monkeypatch, [])
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    agencia(d)
    for _ in range(2):
        d._add("lead", "¿de dónde son las mujeres?")
        d._add("anna", "Son de Rusia, Ucrania y Bielorrusia.")
    res = await d.say("¿de dónde son las mujeres?")
    assert res["action"] == "silent" and not g.contextos


# ── запись, почта, ссылка ──

@pytest.mark.asyncio
async def test_k15_yes_to_hour_booked_by_code(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF)
    agencia(d)
    d._add("anna", OFERTA)
    res = await d.say("sí, me queda bien")
    assert _cal().created and all_text(res)[-1] == servicio.NOMBRE_EMAIL and not g.contextos


@pytest.mark.asyncio
async def test_k16_name_email_after_booking_link_by_code(monkeypatch):
    from datetime import datetime
    when = datetime.fromisoformat("2026-10-27T12:00:00-06:00")
    d, g = dialogo(monkeypatch, {**CALIF, "videocall_event_id": "ev1", "videocall_at": when})
    agencia(d)
    d._add("anna", servicio.NOMBRE_EMAIL)
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    assert res.get("llamada_lista") and len(all_text(res)) == 1 and not g.contextos
