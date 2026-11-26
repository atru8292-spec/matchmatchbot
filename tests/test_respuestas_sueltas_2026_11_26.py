"""Этап 1 плана качества (2026-11-26): ответы на только что заданный вопрос анкеты — кодом
(agente_tools.respuestas_sueltas), а не только если модель вызовет guardar_dato. Живой тест: «si» на
«eres soltero?» не сохранился, бот переспросил. Непонятное — не пишем (решит модель); «no»/«casado» — не пишем
(ошибка молча заблокировала бы лида); возраст — не здесь (edad_suelta, диапазон 28–76)."""
from __future__ import annotations

import pytest

import agente_tools as at
import ai_conversation as rag

FULL = "Platicame de ti - como te llamas, eres soltero? tu edad? a que te dedicas?"
SIN_NOMBRE = "Platicame de ti - eres soltero? tu edad? a que te dedicas?"


def _mem(pregunta):
    return {"prior": [{"direction": "inbound", "sender": "lead", "text": "x"},
                      {"direction": "outbound", "sender": "anna", "text": pregunta}],
            "ultimo_mensaje_anna": pregunta, "ya_hecho": {}}


def _parse(pregunta, texto):
    m = _mem(pregunta)
    base = rag.datos_de_texto(texto, m)
    return {**base, **at.respuestas_sueltas(texto, m, base)}


@pytest.mark.parametrize("pregunta,texto,want", [
    (FULL, "Juan, si, 35, abogado", {"name": "Juan", "is_single": True, "age": 35, "profession": "abogado"}),
    (FULL, "si 35 abogado", {"is_single": True, "profession": "abogado"}),
    (FULL, "Luis. Soltero. 42. Ingeniero en sistemas", {"name": "Luis", "is_single": True, "age": 42}),
    (FULL, "Pedro Gómez, soltero, 45 años, médico", {"name": "Pedro Gómez", "profession": "médico"}),
    (FULL, "hola soy Miguel, si soy soltero, 38, contador", {"name": "Miguel", "profession": "contador"}),
    (SIN_NOMBRE, "si, 35, abogado", {"is_single": True, "age": 35, "profession": "abogado"}),
    ("y a que te dedicas?", "manejo camiones propios", {"profession": "manejo camiones propios"}),
    ("como te llamas?", "Carlos", {"name": "Carlos"}),
])
def test_understands(pregunta, texto, want):
    got = _parse(pregunta, texto)
    for k, v in want.items():
        assert got.get(k) == v, (k, got)


@pytest.mark.parametrize("pregunta,texto,ausentes", [
    ("como te llamas?", "si", ("name", "is_single")),           # «si» на имя — не имя
    ("y a que te dedicas?", "nop", ("profession",)),
    ("eres soltero?", "tengo novia", ("is_single",)),
    ("eres soltero?", "no, casado", ("is_single",)),             # «нет» — модели, не кодом
    (SIN_NOMBRE, "porque quieres saber?", ("is_single", "profession")),
    ("y a que te dedicas?", "jaja", ("profession",)),
    (FULL, "ok", ("name", "profession", "is_single")),
    ("quieres ir?", "si, Juan, abogado", ("name", "is_single")),  # ничего из анкеты не спрашивали
    (FULL, "abogado", ("name",)),                                # одно слово при вопросе об имени и профессии — не имя
    ("y a que te dedicas?", "soy abogado y tengo 2 hijos", ()),
])
def test_stays_quiet(pregunta, texto, ausentes):
    got = at.respuestas_sueltas(texto, _mem(pregunta), rag.datos_de_texto(texto, _mem(pregunta)))
    for k in ausentes:
        assert k not in got, (k, got)


def test_does_not_override_known():
    m = _mem(FULL)
    assert at.respuestas_sueltas("Juan, si, 35, abogado", m,
                                 {"name": "Pedro", "is_single": True, "profession": "doctor"}) == {}


def test_age_never_parsed_here():
    m = _mem("cuantos años tienes?")
    assert "age" not in at.respuestas_sueltas("25", m, {})
