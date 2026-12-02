"""Звонок агентства 45 минут (владелица 2026-11-26): длительность брони, шаг альтернативы, замок дня, тексты."""
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

import booking
import gcal
from scripts.patch_call_45_2026_11_26 import nuevo_texto

CDMX = booking.CDMX


def test_duracion_agencia_45_evento_15():
    # лиду 45 минут, в календаре окно на час (владелица 2026-12-02)
    assert booking.DURATION == timedelta(minutes=60)
    assert booking.EVENTO_MIN == 30      # в календаре 30 минут (Арина 2026-12-02)


@pytest.mark.asyncio
async def test_alternativa_cada_media_hora(monkeypatch):
    # всё занято до 11:00 → альтернатива на получасе, не «10:45»
    sched = {"Аня": ("America/Mexico_City", "07:00", "14:00")}
    ocupado_hasta = datetime(2026, 12, 1, 11, 0, tzinfo=CDMX)

    async def taken(s, e):
        return {"Аня"} if s < ocupado_hasta else set()
    monkeypatch.setattr(gcal, "slot_taken_names", taken)
    after = datetime(2026, 12, 1, 10, 0, tzinfo=CDMX)
    alt = await booking._find_next_free(after, after - timedelta(days=1), sched)
    assert alt == datetime(2026, 12, 1, 11, 0, tzinfo=CDMX)
    assert alt.minute in (0, 30)


@pytest.mark.asyncio
async def test_pick_assignee_mira_45_minutos(monkeypatch):
    m = AsyncMock(return_value=set())
    monkeypatch.setattr(gcal, "slot_taken_names", m)
    dt = datetime(2026, 12, 1, 10, 0, tzinfo=CDMX)
    await booking._pick_assignee(dt, {"Аня": ("America/Mexico_City", "07:00", "14:00")})
    assert m.call_args.args == (dt, dt + timedelta(minutes=60))      # окно на час


def test_textos_sin_30_minutos():
    for f in ("anna_prompt_agente_tools.md", "anna_prompt_agencia_modelo.md", "anna_prompt_v5.md"):
        s = open(f, encoding="utf-8").read()
        assert "30 min" not in s, f
    import agente
    assert "la llamada de la agencia es gratis y dura 45 minutos" in agente.FRASES_ANNA


def test_patch_solo_el_numero():
    assert nuevo_texto("Son 30 minutos nada más.") == "Son 45 minutos nada más."
    assert nuevo_texto("una videollamada de 30 min, ahí") == "una videollamada de 45 min, ahí"
    assert nuevo_texto("Hemos organizado 30 eventos") is None          # не про минуты — не трогаем
    assert nuevo_texto("30 min y luego 30 minutos") is None             # два — непонятно, руками


def test_antirepeticion_ve_45_minutos():
    import re
    src = open("antirepeticion.py", encoding="utf-8").read()
    assert "(?:30|45)\\s+minutos" in src
    assert re.search(r"(?:30|45)\s+minutos", "Son unos 45 minutos 😊")
