"""Живой тест Риты 2026-12-02 (выбрала ивент, отвечала как лид):

1) «Si» на «y eres soltero?» модель положила в sin_dato как «si es soltero», и команде ушел «ℹ️ Бот ответил не на всё»;
2) «Matchmaking» на «a que te dedicas?» переключил интерес с ивента на агентство;
3) после записи на 13:00 «nos vemos en la llamada a la 1pm» защита назвала незаписанным звонком, и бот предложил тот же
   час заново;
4) с почтой событие переименовалось по интересу («+ MatchMatch»), а не по брони; ивент в календаре 30 минут,
   агентство «MatchMatch Agency».
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

import agente_tools as at
import booking
import interes
from tests.test_agente_tools_2026_10_31 import AJ, agencia, dialogo, fin


# ── 1. «ℹ️ Бот ответил не на всё» только на вопрос или просьбу ──

def test_pregunto():
    for t in ("Si", "Sí", "41", "Matchmaking", "Soltero\n33\nAbogado", "Ok"):
        assert not at.pregunto(t), t
    for t in ("cuanto cuesta?", "dime el precio", "y cuánto dura el evento?", "las chicas tienen hijos?",
              "Cuéntame más", "explícame cómo funciona", "no entiendo"):
        assert at.pregunto(t), t


@pytest.mark.asyncio
async def test_answer_si_no_partial_alert(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   {"Si": [fin(["y cuantos años tienes?"], sin_dato=["si es soltero"])]})
    agencia(d)
    d._add("anna", "ah ok, y eres soltero?")
    res = await d.say("Si")
    assert g.contextos, "модель должна была ответить"
    assert not res.get("sin_respuesta") and not res.get("muchas_sin_respuesta")


@pytest.mark.asyncio
async def test_real_question_still_alerts(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   {"hijos": [fin(["depende de cada una 😊"], sin_dato=["las chicas tienen hijos?"])]})
    agencia(d)
    res = await d.say("las chicas tienen hijos?")
    assert res.get("sin_respuesta") == ["las chicas tienen hijos?"]


# ── 2. ответ на анкету не меняет интерес ──

def test_profession_answer_keeps_interest():
    assert interes.respuesta_de_anketa("Matchmaking", "y a que te dedicas?")
    assert not interes.necesita_modelo("Matchmaking", "event", "y a que te dedicas?")
    assert not interes.necesita_modelo("Matchmaking", "event", "Platicame de ti - como te llamas, eres soltero? tu edad?")


def test_question_after_anketa_still_checked():
    # вопрос лида после вопроса анкеты — модель интереса зовется, как раньше
    assert not interes.respuesta_de_anketa("y el servicio personalizado cuanto cuesta?", "a que te dedicas?")
    assert not interes.respuesta_de_anketa("Matchmaking", "Muchas gracias! Y por último, mándame unas fotos")
    # выбор ветки коротким ответом на вопрос анкеты — модель интереса зовется (ревью 2026-12-02)
    assert not interes.respuesta_de_anketa("Mejor el servicio personalizado", "a que te dedicas?")
    assert not interes.respuesta_de_anketa("quiero la agencia", "a que te dedicas?")


# ── 3. час уже записанного звонка — не «запись без reservar» ──

HOY_10 = datetime(2026, 12, 2, 10, 0, tzinfo=booking.CDMX)                     # «сейчас» в тестах
LEAD_AGENDADO = {"interest": "event", "is_single": True, "age": 41, "profession": "Matchmaking", "photo_received": True,
                 "videocall_event_id": "ev1",
                 "videocall_at": datetime(2026, 12, 2, 19, 0, tzinfo=timezone.utc)}      # среда 2 dic, 13:00 CDMX


@pytest.fixture
def reloj(monkeypatch):
    import agenda
    monkeypatch.setattr(agenda, "ahora", lambda: HOY_10)


def _t(texto: str, lead: dict) -> at.Turno:
    return at.Turno(dict(lead), {"prior": []}, texto, "evento", AJ, [], None)


def _flag(notas: list[str]) -> bool:
    return any("NO está agendada" in n or "sin reservar" in n for n in notas)


@pytest.mark.parametrize("b", ["me pasas tu email? nos vemos en la llamada a la 1pm",
                               "nos vemos hoy a la 1:00 PM 😊",
                               "nos vemos el miércoles 2 de diciembre a la 1pm"])
def test_booked_hour_not_flagged(reloj, b):
    assert not _flag(at.revisar(_t("Rita", LEAD_AGENDADO), [b], {}))


@pytest.mark.parametrize("b", ["nos vemos en la llamada a las 5pm",
                               "listo, ya quedó a la 1pm 😊",                        # «ya quedó» — перенос без reservar
                               "nos vemos mañana a la 1pm",                          # другой день
                               "te agendo el jueves 3 de diciembre a la 1pm",
                               "nos vemos a la 1:30 pm"])                            # другие минуты
def test_other_day_or_hour_still_flagged(reloj, b):
    t = _t("Rita", LEAD_AGENDADO)
    assert not at._hora_agendada(b, t), b
    assert at.revisar(t, [b], {}), b              # какая-то защита ловит (запись без reservar или дата без источника)


def test_number_in_text_is_not_the_hour(reloj):
    # запись на 17:00: «5» в дате не делает «11am» тем же часом (ревью 2026-12-02)
    lead = {**LEAD_AGENDADO, "videocall_at": datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc)}
    t = _t("ok", lead)
    assert not at._hora_agendada("te agendo el jueves 5 de diciembre a las 11am", t)
    assert not at._hora_agendada("nos vemos el 5 a la 1pm", t)
    assert at._hora_agendada("nos vemos a las 5pm", t)


def test_past_booking_does_not_cover(monkeypatch):
    import agenda
    monkeypatch.setattr(agenda, "ahora", lambda: datetime(2026, 12, 3, 10, 0, tzinfo=booking.CDMX))
    assert _flag(at.revisar(_t("Rita", LEAD_AGENDADO), ["nos vemos en la llamada a la 1pm"], {}))


# ── 4. календарь: название по брони, длительность ──

def test_calendar_titles_and_length():
    assert booking.titulo_evento("Rita", True, None) == "Rita + Slavic Latino Night"
    assert booking.titulo_evento("Rita", False, None) == "Rita + MatchMatch Agency"
    assert booking.EVENTO_MIN == 30 and booking.AGENCIA_MIN == 60      # агентство: лиду 45, в календаре час


def test_tipo_guardado():
    assert booking.tipo_guardado({"extra_data": {"videocall_tipo": "evento"}}) == "evento"
    assert booking.tipo_guardado({"extra_data": {}}) is None
    assert booking.tipo_guardado({}) is None


@pytest.mark.asyncio
async def test_booking_saves_tipo(monkeypatch):
    from unittest.mock import AsyncMock

    import db
    import tests.agenda_stub as st
    from tests.test_agente_2026_10_26 import AGENTE
    lead = {"phone": "wa_5215500000006", "name": "Rita"}
    cal = st.Calendario(monkeypatch, lead)
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value=AGENTE))
    when = datetime(2026, 10, 27, 10, 0, tzinfo=booking.CDMX)          # окно Риты
    res = await booking.resolve_and_book(lead, when.isoformat(), st.NOW, tipo="evento")
    assert res.outcome == booking.Outcome.BOOKED
    assert cal.saved[-1]["tipo"] == "evento" and lead["extra_data"]["videocall_tipo"] == "evento"
    assert cal.created[-1][0] == "Rita + Slavic Latino Night" and cal.minutes == [30]
    assert booking.tipo_guardado(lead) == "evento"
