"""Режим agent, финальный прогон 2026-11-02: повтор кодом без переписываний — её приветствие кусками (L019 #1), та же
фраза рядом с её текстом (C25), второй рассказ об ивенте после её приветствия ивента (A22, C32), его Инстаграм без его
вопроса (L019 #2); «la mayoría habla inglés» без факта (C23)."""
from __future__ import annotations

import pytest

import agente_tools as at
import servicio
from tests.test_agente_tools_2026_10_31 import CALIF, SALUDO, agencia, dialogo, fin, revision
from tests.test_agente_tools_2026_11_01b import _turno
from tests.test_rag_e2e import all_text

SALUDO_EV = ["Hola, soy Anna, fundadora de Match Match Agency 🤍",
             "El 18 de noviembre tenemos Slavic-Latino Connect Night en Polanco, CDMX. Esta vez es una noche de máscaras 🎭",
             "Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍"]


def test_greeting_repeated_in_pieces_dropped():
    bienvenida = servicio.BIENVENIDA
    t = _turno({}, "Hola, Anna. Cómo te encuentras?", saludo=[bienvenida])
    trozo = [x for x in bienvenida.split("\n") if len(x) > 40][0].strip()
    assert at.quitar_repetido(t, ["¡Hola! Muchas gracias por tu mensaje 😊", trozo, "Muy bien, gracias 😊"]) == \
        ["Muy bien, gracias 😊"]


def test_own_sentence_inside_her_text_dropped():
    t = _turno({}, "¿cómo funciona?")
    suyo = servicio.COMO_FUNCIONA if isinstance(servicio.COMO_FUNCIONA, str) else servicio.COMO_FUNCIONA[0]
    frase = at.rag._sentences(suyo)[0]
    assert at.quitar_repetido(t, [frase, suyo]) == [suyo]


def test_same_own_bubble_twice_once():
    t = _turno({}, "ok")
    b = "Buscamos parejas según lo que tú buscas en una relación."
    assert at.quitar_repetido(t, [b, b]) == [b]


def test_event_after_event_greeting_dropped_price_kept():
    t = _turno({"interest": "event"}, "¿cuándo es el próximo evento y cuánto cuesta?", saludo=SALUDO_EV)
    out = at.quitar_repetido(t, ["Es el 18 de noviembre a las 8:30 PM en Polanco.", "La entrada cuesta $6,000 MXN."])
    assert out == ["La entrada cuesta $6,000 MXN."]
    assert not any("una sola vez" in n for n in at.revisar(t, out, {}))


def test_event_once_without_greeting_kept():
    t = _turno({"interest": "event"}, "¿qué día es?")
    b = "Es el 18 de noviembre a las 8:30 PM en Polanco."
    assert at.quitar_repetido(t, [b]) == [b]


def test_instagram_not_offered_unless_he_mentioned():
    t = _turno(CALIF, "Me interesa, ¿qué me dices?")
    pegado = "¿Tienes Instagram? Si prefieres, puedes pasarme tu cuenta 😊"
    assert at.quitar_repetido(t, [servicio.FOTOS, pegado]) == [servicio.FOTOS]
    t2 = _turno(CALIF, "¿Puedo enviarte mi Instagram?")
    assert at.quitar_repetido(t2, ["Claro, pásame tu usuario de Instagram 😊"]) == ["Claro, pásame tu usuario de Instagram 😊"]
    t3 = _turno({}, "¿Esto es real?")
    agencia_ig = "Puedes vernos en Instagram @matchmatchagency."
    assert at.quitar_repetido(t3, [agencia_ig]) == [agencia_ig]


def test_nothing_left_keeps_original():
    t = _turno(CALIF, "ok")
    assert at.quitar_repetido(t, ["¿Tienes Instagram?"]) == ["¿Tienes Instagram?"]


def test_language_singular_needs_fact():
    t = _turno(CALIF, "¿Las mujeres hablan español?")
    notas = at.revisar(t, ["La mayoría habla inglés y algunas también español."], {})
    assert any("religión o idioma" in n for n in notas)


@pytest.mark.asyncio
async def test_event_greeting_and_model_event_no_rewrite(monkeypatch):
    """C32: приветствие ивента кодом и ответ модели с датой — дата вырезана, цена уходит, без переписываний."""
    revision(monkeypatch, [])
    d, g = dialogo(monkeypatch, {"interest": "event"},
                   {"evento": [fin(["Es el 18 de noviembre a las 8:30 PM.", "La entrada cuesta $6,000 MXN."])]})
    res = await d.say("Hola, ¿cuándo es el próximo evento y cuánto cuesta?")
    t = all_text(res)
    assert not g.correcciones and at.NO_SE not in t
    assert "Es el 18 de noviembre a las 8:30 PM." not in t and "La entrada cuesta $6,000 MXN." in t


@pytest.mark.asyncio
async def test_slots_follow_his_vague_time_when_model_gives_no_day(monkeypatch):
    """L034 #5: «¿Qué tal mañana en la tarde?», модель вызвала horarios_libres без дня — час завтра после обеда."""
    from tests import agenda_stub
    d, _ = dialogo(monkeypatch, CALIF)
    agenda_stub.Calendario(monkeypatch, d.lead, now=agenda_stub.NOW)
    t = _turno(CALIF, "Hola Anna, sí, claro que tengo tiempo para la llamada. ¿Qué tal mañana en la tarde? 😊")
    primero = (await t.horarios_libres(tipo="agencia"))["slots"][0]["slot"]
    assert primero.startswith("2026-10-27") and int(primero[11:13]) >= 12
    t2 = _turno(CALIF, "sí, cuando tú puedas")
    assert (await t2.horarios_libres(tipo="agencia"))["slots"][0]["slot"].startswith("2026-10-26")


def test_short_answer_left_after_repeat_kept():
    """Ревью: от повтора остался короткий ответ на его вопрос («Cuesta 6,000 MXN.») — не выбрасывать."""
    t = _turno({"interest": "event"}, "¿cuánto cuesta?", saludo=SALUDO_EV)
    out = at.quitar_repetido(t, ["Es el 18 de noviembre en Polanco. Cuesta 6,000 MXN.", "¿Te animas?"])
    assert out == ["Cuesta 6,000 MXN.", "¿Te animas?"]


def test_event_price_sentence_kept_after_greeting():
    t = _turno({"interest": "event"}, "¿cuánto cuesta el Connect Night?", saludo=SALUDO_EV)
    b = "El Connect Night cuesta $6,000 MXN."
    assert at.quitar_repetido(t, [b]) == [b]
