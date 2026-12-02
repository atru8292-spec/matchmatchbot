"""Живой тест Ани 2026-12-02: анкета и «y me pasas tu número?» → номер → «gracias!» → «Soltero», «33», «Abogado»
не записались, и бот спросил анкету снова. Ответы после короткой вежливости относятся к вопросу ходом раньше."""
from __future__ import annotations

import agente_tools as at
import ai_conversation as rag
import memory
import servicio


def _m(sender, text):
    return {"sender": sender, "direction": "inbound" if sender == "lead" else "outbound", "text": text, "meta": {}}


HIST = [_m("lead", "Hola"), _m("anna", servicio.ANKETA), _m("anna", at.PIDE_WHATSAPP),
        _m("lead", "[compartió su número: +525525098289]"), _m("anna", "gracias!")]


def test_turno_preguntado_skips_short_ack():
    mem = {"prior": HIST}
    assert servicio.ANKETA in memory.turno_preguntado(mem)
    # последний ход с вопросом — он и есть
    mem2 = {"prior": HIST + [_m("lead", "ok"), _m("anna", "cuantos años tienes?")]}
    assert memory.turno_preguntado(mem2) == ["cuantos años tienes?"]
    # длинный ответ без вопроса — не «вежливость»: ход не перескакиваем
    largo = "Somos una agencia boutique de matchmaking y te presentamos mujeres eslavas que buscan algo serio."
    mem3 = {"prior": HIST + [_m("lead", "como funciona"), _m("anna", largo)]}
    assert memory.turno_preguntado(mem3) == [largo]


def test_bare_answers_after_number_are_saved():
    mem = {"prior": HIST + [_m("lead", "Soltero"), _m("lead", "33"), _m("lead", "Abogado")], "settings": {}}
    texto = "Soltero\n33\nAbogado"
    d = rag.datos_de_texto(texto, mem)
    sueltas = at.respuestas_sueltas(texto, mem, d)
    datos = {**d, **sueltas}
    assert datos.get("age") == 33
    assert datos.get("is_single") is True
    assert (datos.get("profession") or "").lower() == "abogado"
    assert at.edad_suelta("33", {"prior": HIST + [_m("lead", "33")]}) == 33


def test_without_question_nothing_guessed():
    """Бот ни о чем не спрашивал — голое «33» не возраст (как раньше)."""
    mem = {"prior": [_m("lead", "Hola"), _m("anna", "gracias!")], "settings": {}}
    assert not rag.datos_de_texto("33", mem).get("age")
