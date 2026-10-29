"""Живой прогон на настоящих лидах 2026-10-29: ошибки записи на звонок и текстов кода, найденные в первом круге
(лид отказался — записали; два времени — записали не то; «mañana en la tarde» — 11:00; «el sistema» лиду; после фото
и просьбы о звонке — только «gracias»; приглашение рядом со временем). Модель и календарь — заглушки."""
from __future__ import annotations

import pytest

import agenda
import agente
import servicio
from tests import agenda_stub
from tests.test_agente_2026_10_26 import dialogo, en_agencia, r
from tests.test_rag_e2e import all_text


def _cal():
    return agenda_stub.Calendario.ultimo


def _ok(d):
    d.lead.update(interest="agency", is_single=True, age=40, profession="contador", photo_received=True)
    en_agencia(d, invitado=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("txt,dia,hora", [("Sí, claro. ¿Qué tal mañana en la tarde?", 27, 12),
                                          ("Claro, dime cuándo te va bien. ¿Hoy en la tarde te parece?", 26, 12)])
async def test_vague_time_window_respected(monkeypatch, txt, dia, hora):
    d, g = dialogo(monkeypatch, guion={txt[:8]: [r([], acepta_llamada=True)]})
    _ok(d)
    oferta = all_text(await d.say(txt))[-1]
    assert oferta.startswith("Estás disponible") and f" {dia} de octubre a las {hora}:00 PM" in oferta


@pytest.mark.asyncio
async def test_refusal_with_other_time_not_booked(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"difícil": [r([])]})
    _ok(d)
    d._add("anna", agenda.oferta_texto(agenda_stub.NOW.replace(day=26, hour=11)))
    res = await d.say("Hola Anna, a las 11 am del lunes me queda difícil, ¿podemos a las 7 pm ese mismo día? Gracias!")
    assert not _cal().created and "9am a 4pm" in all_text(res)[-1]       # его 19:00 вне часов — её часы с 9


@pytest.mark.asyncio
async def test_two_times_in_two_zones_not_booked(monkeypatch):
    d, g = dialogo(monkeypatch)
    _ok(d)
    d._add("anna", agenda.oferta_texto(agenda_stub.NOW.replace(day=26, hour=11)))
    await d.say("Hola Anna, 11am CDMX es a las 9am para mí en Tijuana, muy temprano, ¿podemos a las 7pm hora Tijuana?")
    assert not _cal().created


@pytest.mark.asyncio
async def test_hour_after_her_hours_booked_today(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"7pm": [r([], acepta_llamada=True)]})
    _ok(d)
    r1 = await d.say("Si, tengo tiempo hoy a las 7pm para la llamada")
    assert "9am a 4pm" in all_text(r1)[-1]
    r2 = await d.say("Ok, pues a las 4pm me queda bien")
    assert _cal().created and all_text(r2)[0].startswith("¡Listo! Te confirmo la videollamada: lunes 26 de octubre a las 4:00 PM")


def test_hours_text_from_nine_for_leads():
    assert agenda.horas_lead("7am a 4pm", 9) == "9am a 4pm" and agenda.horas_lead("10am a 2pm", 9) == "10am a 2pm"


@pytest.mark.asyncio
async def test_no_system_talk(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"cuánto": [r(["Claro 😊 El sistema te va a proponer una hora.", "Son de Rusia."])]})
    en_agencia(d)
    t = all_text(await d.say("¿y de dónde son? ¿cuánto tiempo llevan?"))
    assert not any("sistema" in x.lower() for x in t)


@pytest.mark.asyncio
async def test_photo_after_asking_for_call_offers_time(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 38, "profession": "ventas"},
                   guion={"Cuándo": [r([])]})
    en_agencia(d)
    d._add("lead", "me interesa la llamada para que me expliques bien todo. ¿Qué hora tienes disponible?")
    d._add("anna", servicio.FOTOS)
    res = await d.say("Gracias, Anna. ¿Cuándo hacemos la llamada?", photo=True)
    t = all_text(res)
    assert t[-1].startswith("Estás disponible") and servicio.INVITACION not in t


@pytest.mark.asyncio
async def test_cant_attend_event_no_event_call(monkeypatch):
    lead = {"interest": "event", "name": "Iván", "is_single": True, "age": 46, "profession": "sistemas",
            "rag_estado": {"espera_siguiente_evento": True}}
    d, g = dialogo(monkeypatch, lead, guion={"fotos": [r(["¡Gracias por las fotos! 😊"])]})
    assert await agente.invitar_evento({**d.lead, "photo_received": True}, {"settings": {}, "prior": [], "ya_hecho": {}},
                                       "aquí van mis fotos") is None


def test_event_night_words_are_event():
    import interes
    assert interes.pregunta_evento("envíame info para participar en alguna noche de conexión")
    assert agente._NO_EVENTO_RE.search("Me interesa más lo personalizado, no tanto eventos")
