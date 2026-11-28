"""Живая проверка 2026-11-28: легкий вопрос трижды за диалог; «es para uso interno…» в ответ на «¿y cómo pago?»."""
from __future__ import annotations

from types import SimpleNamespace

import agente_tools as at

L = at.PREGUNTA_LIGERA


def _t(texto, turnos, monkeypatch):
    monkeypatch.setattr(at, "_turnos_bot", lambda mem: turnos)
    return SimpleNamespace(texto=texto, mem={})


def test_ligera_not_again_within_three_turns(monkeypatch):
    t = _t("Soy de Argentina, igual se puede?", [["si es posible"], ["son de rusia. " + L], ["hola"]], monkeypatch)
    assert at.sin_ligera_repetida(t, ["si, si es posible aunque estes en argentina. " + L]) == \
        ["si, si es posible aunque estes en argentina."]


def test_ligera_ok_if_not_recent(monkeypatch):
    t = _t("ok", [["a"], ["b"], ["c"], [L]], monkeypatch)
    assert at.sin_ligera_repetida(t, [L]) == [L]


def test_para_que_dropped_when_not_asked(monkeypatch):
    t = _t("¿y cómo pago?", [], monkeypatch)
    out = at.sin_para_que_fuera(t, ["es para uso interno, para conocer a cada asistente del evento",
                                    "Puedes comprar tu boleto aquí: https://x"])
    assert out == ["Puedes comprar tu boleto aquí: https://x"]


def test_para_que_kept_when_asked(monkeypatch):
    t = _t("¿para qué quieres mis fotos?", [], monkeypatch)
    b = ["es para uso interno, para conocer a cada asistente del evento"]
    assert at.sin_para_que_fuera(t, b) == b


def test_women_count_patch_plan():
    from scripts import patch_women_count_2026_11_28 as p
    cur = {k: f"texto {old} fin" for k, (old, new) in p.CAMBIOS.items()}
    ch, err = p.plan(cur, revert=False)
    assert not err and all("10,000" in v and "3,000" not in v and "6,000" not in v for v in ch.values())
    assert p.plan(ch, revert=False) == ({}, [])                       # повторно — нечего менять
    back, err = p.plan(ch, revert=True)
    assert not err and back == cur
    assert p.plan({**cur, ("knowledge", "agency_about"): "otro"}, revert=False)[1]
