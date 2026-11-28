"""Опрос после ивента включаем (владелица 2026-11-28: «сбор обратной связи важен, его надо вести»): в день после
ивента гостю — один опрос, без утреннего «cómo te fue ayer?»; в списке гостей для Ани — понятные даты."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

import db
import escalation
import scheduler
import sender
from zoneinfo import ZoneInfo

MX = ZoneInfo("America/Mexico_City")


def _settings(survey: str | None):
    base = {"event_active": "1", "event_date": "2026-12-09", "event_time": "8:30 PM",
            "event_address": "Zona Hotelera, Cancún"}
    if survey is not None:
        base["post_event_survey_enabled"] = survey
    return AsyncMock(side_effect=lambda keys: {k: base.get(k) for k in keys} if keys != scheduler.EVENT_KEYS
                     else {k: base.get(k) for k in keys})


@pytest.mark.asyncio
@pytest.mark.parametrize("survey,expect", [("1", 0), ("0", 1), (None, 1)])
async def test_checkin_skipped_when_survey_on(monkeypatch, survey, expect):
    monkeypatch.setattr(db, "get_settings", _settings(survey))
    monkeypatch.setattr(db, "get_scenario_template", AsyncMock(return_value="Hola! 🤍 cómo te fue ayer?"))
    recips = AsyncMock(return_value=[{"phone": "tg_1", "whatsapp_name": None, "name": None, "funnel_stage": "event_attended"}])
    monkeypatch.setattr(db, "event_recipients", recips)
    monkeypatch.setattr(db, "event_reminder_sent", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "log_event_reminder", AsyncMock())
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=set()))
    send = AsyncMock(return_value=1); monkeypatch.setattr(sender, "send", send)
    n = await scheduler.run_event_reminders(now=datetime(2026, 12, 10, 10, 30, tzinfo=MX).astimezone(timezone.utc))
    assert n == expect
    assert send.await_count == expect


@pytest.mark.asyncio
async def test_list_alert_has_clear_dates(monkeypatch):
    got = {}

    async def fake(text, kb=None, **kw):
        got["text"] = text
        return 1
    monkeypatch.setattr(escalation, "_send_business_alert", fake)
    await escalation.notify_encuesta_lista("2026-12-09", [{"phone": "tg_1", "nombre": "Juan"}])
    t = got["text"]
    assert "Опрос после ивента 9 декабря: уйдет 10 декабря в 12:00" in t
    assert "После ивента убери тех, кто не пришел" in t and "ё" not in t


# ── хороший ответ на опрос: бот один раз благодарит её словами ──

import encuesta  # noqa: E402
from tests.test_encuesta_2026_11_03 import GUEST, FakeDB  # noqa: E402


@pytest.mark.parametrize("t", ["me encantó todo, la pasé increíble", "estuvo muy padre, gracias!", "Excelente evento 🙌",
                               "todo super bien", "la pase muy bien, me gusto mucho"])
def test_opinion_buena(t):
    assert encuesta.opinion_buena(t)


@pytest.mark.parametrize("t", ["estuvo bien pero había pocas mujeres", "me gustó, aunque la música muy alta",
                               "no me gustó", "podrían mejorar la comida", "estuvo increíble, cuándo es el próximo?",
                               "no pude ir", "regular", "estuvo aburrido",
                               # ревью 2026-11-28: отрицание, «но» без pero, просьбы без «?», не был
                               "No estuvo bien, la verdad", "No la pasé bien", "No lo disfruté", "Nada me gustó",
                               "Nunca me gustó tanto un evento así", "estuvo bien, nada especial",
                               "No asistí, vi las fotos y estuvo genial", "Me encantó, pásame el contacto de Valeria",
                               "Me encantó, quiero ir al próximo", "Me encantó, cuál es el siguiente",
                               "Excelente, avísame cuando haya otro", "Me gustó mucho, solo que había muchos hombres",
                               "Estuvo bien, lo único fue el ruido", "Genial, ojalá y haya más mujeres"])
def test_opinion_no_buena(t):
    assert not encuesta.opinion_buena(t)


@pytest.fixture
def env2(monkeypatch):
    fdb = FakeDB()
    fdb.manual_after = False
    fdb.tmpl24 = ("Ay qué bueno, me da gusto 🤍\n\nMe encantaría platicar contigo 1:1.\n\n"
                  "¿Te late una videollamada corta? ¿Cuándo te queda? Atiendo de [horario_llamada] 😊")

    async def tmpl(sid):
        return fdb.tmpl24 if sid == 24 else None
    fdb.get_scenario_template = tmpl

    async def mws(phone, since):
        return fdb.manual_after
    fdb.manager_wrote_since = mws
    sent, alerts = [], []
    monkeypatch.setattr(encuesta, "db", fdb)

    async def send(phone, msgs):
        sent.append((phone, msgs))
        return len(msgs)
    monkeypatch.setattr(encuesta.sender, "send", send)
    for name in ("notify_feedback", "notify_error"):
        async def rec(*a, _n=name, **k):
            alerts.append((_n, a, k))
            return 1
        monkeypatch.setattr(encuesta.escalation, name, rec)
    return fdb, sent, alerts


async def _encuesta_enviada(fdb):
    await fdb.log_event_meta(GUEST["phone"], encuesta.K_ENVIADA, {"event_date": "2026-12-09"})


@pytest.mark.asyncio
async def test_good_answer_gets_her_scenario_24_once(env2):
    """Хороший ответ — её сценарий №24 («Лиду понравилось на ивенте») по абзацам, без «¿¡»; один раз."""
    fdb, sent, alerts = env2
    await _encuesta_enviada(fdb)
    assert await encuesta.tomar_opinion(GUEST["phone"], GUEST, "me encantó, la pasé increíble")
    assert sent == [(GUEST["phone"], ["Ay qué bueno, me da gusto 🤍", "Me encantaría platicar contigo 1:1.",
                                      "Te late una videollamada corta? Cuándo te queda? Atiendo de [horario_llamada] 😊"])]
    resp = [m for _, k, m, _ in fdb.events if k == encuesta.K_RESPUESTA]
    assert resp[0]["gracias"] is True and fdb.notes and not alerts


@pytest.mark.asyncio
async def test_reply_after_thanks_goes_normal_path(env2):
    """После №24 (зовет на звонок) ответ гостя — разговор, не отзыв: обычный путь (Ане «купил билет и написал»)."""
    fdb, sent, _ = env2
    await _encuesta_enviada(fdb)
    assert await encuesta.tomar_opinion(GUEST["phone"], GUEST, "me encantó todo")
    assert not await encuesta.tomar_opinion(GUEST["phone"], GUEST, "si claro, el jueves me late")
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_fallback_text_without_scenario(env2):
    fdb, sent, _ = env2
    fdb.tmpl24 = None
    await _encuesta_enviada(fdb)
    assert await encuesta.tomar_opinion(GUEST["phone"], GUEST, "me encantó todo")
    assert sent == [(GUEST["phone"], [encuesta.GRACIAS])]


@pytest.mark.asyncio
async def test_mixed_answer_not_thanked(env2):
    fdb, sent, _ = env2
    await _encuesta_enviada(fdb)
    assert await encuesta.tomar_opinion(GUEST["phone"], GUEST, "estuvo bien pero había pocas mujeres")
    assert not sent


@pytest.mark.asyncio
async def test_not_thanked_if_human_already_wrote(env2):
    fdb, sent, _ = env2
    fdb.manual_after = True
    await _encuesta_enviada(fdb)
    assert await encuesta.tomar_opinion(GUEST["phone"], GUEST, "me encantó todo")
    assert not sent


@pytest.mark.asyncio
async def test_not_thanked_in_manual_chat(env2):
    """Чат ведет человек (ручной режим) — бот не встревает, отзыв в сводку."""
    fdb, sent, _ = env2
    await _encuesta_enviada(fdb)
    assert await encuesta.tomar_opinion(GUEST["phone"], {**GUEST, "mode": "manual"}, "me encantó todo")
    assert not sent


@pytest.mark.asyncio
async def test_review_without_survey_not_thanked(env2):
    """Отзыв без опроса — как раньше: Ане алерт, бот не отвечает."""
    fdb, sent, alerts = env2
    assert await encuesta.tomar_opinion(GUEST["phone"], GUEST, "el evento estuvo increíble")
    assert not sent and alerts and alerts[0][0] == "notify_feedback"


def test_gracias_text_her_rules():
    t = encuesta.GRACIAS
    assert "¿" not in t and "¡" not in t and "perfil" not in t and "avis" not in t
    import re as _re
    assert len(_re.findall(r"[\U0001F300-\U0001FAFF☀-➿]", t)) == 1
