"""Отчет (документ Риты, 2026-11-28): утренние подтверждения звонков (история в events) и «лиды месяца»."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import confirmacion as cf
import crm_reports_api
import db
from tests.test_confirmacion_2026_11_26 import CALL, NOW, _lead, io  # noqa: F401


@pytest.fixture
def hist(monkeypatch):
    log = AsyncMock()
    monkeypatch.setattr(db, "log_event_meta", log)
    return log


def _estados(log):
    return [c.args[2]["estado"] for c in log.call_args_list if c.args[1] == "call_confirm"]


@pytest.mark.asyncio
@pytest.mark.parametrize("texto,estado", [("✅ Confirmo", "confirmado"), ("❌ Cancelar", "cancelado"),
                                          ("🕐 Cambiar horario", "cambio"), ("llego 10 min tarde", "texto")])
async def test_answer_logged(io, hist, texto, estado):  # noqa: F811
    await cf.manejar("tg_555", _lead(), texto, manual=False, now=NOW)
    assert _estados(hist) == [estado]
    assert hist.call_args.args[2]["at"] == CALL.isoformat()


@pytest.mark.asyncio
async def test_sent_logged_only_after_send(monkeypatch, hist):
    monkeypatch.setattr(db, "set_call_confirm", AsyncMock())
    await cf.antes_de_enviar("tg_1", CALL, NOW)
    assert _estados(hist) == []                       # до отправки — не «отправили»
    await cf.enviado("tg_1", CALL)
    assert _estados(hist) == ["enviado"]


@pytest.mark.asyncio
async def test_history_failure_does_not_break(io, monkeypatch):  # noqa: F811
    monkeypatch.setattr(db, "log_event_meta", AsyncMock(side_effect=RuntimeError("db")))
    assert await cf.manejar("tg_555", _lead(), "✅ Confirmo", manual=False, now=NOW)
    assert io["send"].call_args.args[1] == [cf.RESP_CONFIRMO]


def test_report_shapes():
    out = crm_reports_api.build_report({"confirmations": {"enviado": 5, "confirmado": 3, "sin_respuesta": 1},
                                        "cohort": {"leads": 10, "call": 4, "won_agency": 1, "won_event": 2}}, [], "2026-12")
    assert out["confirmations"] == {"sent": 5, "confirmed": 3, "rescheduled": 0, "cancelled": 0, "text": 0, "noAnswer": 1}
    assert out["cohort"]["call"] == 4
    assert crm_reports_api.build_report({}, [], "2026-12")["confirmations"] is None
