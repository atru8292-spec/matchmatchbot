"""Ивент после анкеты и фото (владелица 2026-11-29): «сначала спасибо за фото, тут ссылка на билет, и следом отдельно
про звонок», дословно её тексты, без модели; на «sí» — запись, как раньше."""
from __future__ import annotations

import pytest

import agenda
import agente_tools as at
from tests import agenda_stub
from tests.test_agente_tools_2026_10_31 import dialogo
from tests.test_rag_e2e import all_text

LEAD = {"interest": "event", "name": "Iván", "is_single": True, "age": 38, "profession": "arquitecto"}


@pytest.fixture
def vigente(monkeypatch):
    monkeypatch.setattr(at.interes, "evento_vigente", lambda settings: True)


@pytest.mark.asyncio
async def test_photo_gives_thanks_link_then_call(monkeypatch, vigente):
    d, g = dialogo(monkeypatch, LEAD, guion={})          # модель не нужна: любой её вызов — ошибка теста
    d._add("lead", "🎉 El evento")
    d._add("anna", "platicame de ti - como te llamas, eres soltero? tu edad? a que te dedicas?")
    d._add("lead", "me llamo Iván, soy soltero, tengo 38 y soy arquitecto")
    d._add("anna", "Muchas gracias! Y por último, mándame unas fotos de ti por favor")
    r = await d.say("", photo=True)
    t = all_text(r)
    assert t[:3] == [at.GRACIAS_FOTOS_EVENTO, agenda.LINK_EVENTO, t[2]]
    assert t[2] == agenda.INVITA_EVENTO and t[3].startswith("estas disponible para una breve video llamada")
    assert t[3].endswith("hora de Ciudad de México?")
    assert sum(x.count("☺️") + x.count("😊") + x.count("🤍") for x in t) <= 1   # не больше одного смайлика
    r2 = await d.say("sí, perfecto")
    assert agenda_stub.Calendario.ultimo.created, all_text(r2)


@pytest.mark.asyncio
async def test_photo_with_question_goes_to_model(monkeypatch, vigente):
    """Фото вместе с вопросом — отвечает модель (на вопрос), не готовый текст."""
    from tests.test_agente_tools_2026_10_31 import fin
    d, g = dialogo(monkeypatch, LEAD, guion={"cuánto cuesta": [fin(["el boleto cuesta $6,000 MXN"])]})
    d._add("lead", "🎉 El evento")
    d._add("anna", "Muchas gracias! Y por último, mándame unas fotos de ti por favor")
    r = await d.say("aquí van, ¿cuánto cuesta?", photo=True)
    assert at.GRACIAS_FOTOS_EVENTO not in all_text(r)
