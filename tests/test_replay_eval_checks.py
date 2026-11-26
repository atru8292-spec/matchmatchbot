"""Проверки стенда scripts/replay_eval (этап 2, 2026-11-26): ловят ошибки и не ругаются на норму."""
from scripts.replay_eval import check_turn


def test_clean_turn():
    assert check_turn({}, ["Platicame de ti - eres soltero? tu edad? a que te dedicas?"], [], False) == []


def test_repregunta_known_single():
    assert "repregunta:is_single" in check_turn({"is_single": True}, ["eres soltero?"], [], False)


def test_emoji_two_turns():
    assert "emoji_seguido" in check_turn({}, ["claro 😊"], ["gracias 😊"], False)
    assert "emoji_seguido" not in check_turn({}, ["claro 😊"], ["gracias"], False)


def test_pagina_sin_link():
    assert "pagina_sin_link" in check_turn({}, ["en la pagina del boleto ves fotos"], [], False)
    assert "pagina_sin_link" not in check_turn({}, ["en la pagina: https://x.com/a"], [], False)


def test_foto_temprana():
    assert "foto_temprana" in check_turn({"is_single": True}, ["mandame unas fotos tuyas porfa"], [], False)
    full = {"is_single": True, "age": 35, "profession": "abogado"}
    assert "foto_temprana" not in check_turn(full, ["mandame unas fotos tuyas porfa"], [], False)


def test_demasiadas_preguntas():
    assert "demasiadas_q" in check_turn({}, ["a?", "b?", "c?"], [], False)
    assert "demasiadas_q" not in check_turn({}, ["a?", "b?"], [], False)


def test_confirma_sin_reserva():
    assert "confirma_sin_reserva" in check_turn({}, ["nos vemos en la llamada el lunes"], [], False)
    assert "confirma_sin_reserva" not in check_turn({}, ["nos vemos en la llamada el lunes"], [], True)
    assert "confirma_sin_reserva" not in check_turn({}, ["nos vemos en el evento"], [], False)


def test_prohibido():
    assert "prohibido" in check_turn({}, ["para completar tu perfil"], [], False)
    assert "prohibido" in check_turn({}, ["¿cómo estás?"], [], False)
    assert "prohibido" not in check_turn({}, ["¡Hola! 🤍"], [], False)        # её приветствие №1


def test_foto_ok_when_data_given_same_turn():
    after = {"is_single": True, "age": 35, "profession": "abogado"}
    assert "foto_temprana" not in check_turn({}, ["mandame unas fotos tuyas porfa"], [], False, after)
