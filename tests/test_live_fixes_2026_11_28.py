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


def test_ligera_removed_always(monkeypatch):
    """2026-11-29 (владелица): у Ани такой фразы нет — вырезаем всегда и в любых словах модели."""
    t = _t("ok", [["a"], ["b"], ["c"], ["d"]], monkeypatch)
    assert at.sin_ligera_repetida(t, ["claro! " + L]) == ["claro!"]
    assert at.sin_ligera_repetida(t, ["te entiendo. que es lo más importante para ti en una pareja?", "x"]) == \
        ["te entiendo.", "x"]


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


# ── ветка ивента (владелица 2026-11-28 по живой проверке) ──

def test_duda_evento_shows_event(monkeypatch):
    s = {"event_active": "1", "event_date": "2099-01-01"}
    monkeypatch.setattr(at.interes, "evento_vigente", lambda settings: True)
    assert at.duda_evento("mmm lo pienso", "evento", {}, s) == (at.DUDA_FOTOS, {"send_event_photo": True})
    assert at.duda_evento("lo pienso", "evento", {"foto_enviada": True}, s) == (at.DUDA_VIDEO, {"send_event_video": True})
    assert at.duda_evento("lo pienso", "agencia", {}, s) is None                      # агентство — как раньше
    assert at.duda_evento("lo pienso, ¿cuánto cuesta?", "evento", {}, s) is None      # вопрос — обычный путь
    assert not any("busqueda" in x or "agencia" in x for x in at.DUDA_FOTOS + at.DUDA_VIDEO)


def test_no_light_question_after_ticket_link(monkeypatch):
    t = _t("¿y cómo pago?", [], monkeypatch)
    out = at.sin_ligera_repetida(t, ["Puedes comprar tu boleto aquí: https://x.com/b", L])
    assert out == ["Puedes comprar tu boleto aquí: https://x.com/b"]


import pytest  # noqa: E402


@pytest.mark.asyncio
async def test_event_value_added_after_date(monkeypatch):
    import knowledge
    monkeypatch.setattr(at.interes, "evento_vigente", lambda settings: True)
    monkeypatch.setattr(at, "_turnos_bot", lambda mem: [])

    async def recs():
        return [{"id": "event_what", "contenido_es": "Es una noche para conocer en persona a mujeres eslavas solteras."},
                {"id": "event_attendees", "contenido_es": "Van 30 mujeres eslavas solteras y 30 hombres solteros."}]
    monkeypatch.setattr(knowledge, "records", recs)
    t = SimpleNamespace(ruta="evento", settings={}, texto="¿cuándo es?", mem={})
    out = await at.con_valor_evento(t, ["es el 9 de diciembre a las 8:30 pm en cancún.", "como te llamas?"])
    assert out[1].startswith("Es una noche para conocer") and "30 mujeres" in out[1] and out[2] == "como te llamas?"
    t2 = SimpleNamespace(ruta="agencia", settings={}, texto="¿cuándo es?", mem={})
    assert await at.con_valor_evento(t2, ["x"]) == ["x"]


def test_where_they_live_uses_full_fact():
    hecho = ("Muchas viven en México y otras siguen en sus países, abiertas a mudarse. En nuestra base hay más de "
             "10,000 mujeres y te presento a las que van con tus preferencias.")
    t = SimpleNamespace(listos={"agency_women_location": [hecho]})
    out = at.con_hecho_literal(t, ["muchas viven en mexico y otras siguen en sus paises, abiertas a mudarse. en la "
                                   "llamada te platico los detalles. eres soltero?"])
    assert out[0] == hecho and out[1] == "eres soltero?" and not any("llamada" in x for x in out)
    assert at.con_hecho_literal(t, [hecho]) == [hecho]                      # уже целиком — не трогаем
    assert at.con_hecho_literal(SimpleNamespace(listos={}), ["x"]) == ["x"]


@pytest.mark.asyncio
async def test_event_value_before_question_on_button(monkeypatch):
    """Кнопка «El evento»: дату ставит код до ответа модели, в ответе модели только вопрос — факт про ивент идет
    первым, вопрос последним (тест владелицы 2026-11-29: «Van 30…» пришло после «platicame de ti…»)."""
    import knowledge
    monkeypatch.setattr(at.interes, "evento_vigente", lambda settings: True)
    monkeypatch.setattr(at, "_turnos_bot", lambda mem: [])

    async def recs():
        return [{"id": "event_what", "contenido_es": "Es una noche para conocer en persona a mujeres eslavas solteras."},
                {"id": "event_attendees", "contenido_es": "Van 30 mujeres eslavas solteras y 30 hombres solteros."}]
    monkeypatch.setattr(knowledge, "records", recs)
    t = SimpleNamespace(ruta="evento", settings={}, texto="🎉 El evento", mem={})
    pregunta = "platicame de ti - como te llamas, eres soltero? tu edad? a que te dedicas?"
    out = await at.con_valor_evento(t, [pregunta])
    assert "30 mujeres" in out[0] and out[-1] == pregunta


def test_button_press_sends_video_without_photos():
    """На кнопку «El evento» с первым видео фото не шлем; на вопрос про ивент — шлем; уже слали — нет."""
    assert at.manda_fotos("🎉 El evento", False, True, {}) is False
    assert at.manda_fotos("¿qué hay en el evento?", False, True, {}) is True
    assert at.manda_fotos("🎉 El evento", True, True, {}) is True          # модель решила сама (спросил «что там»)
    assert at.manda_fotos("¿qué hay en el evento?", True, True, {"foto_enviada": True}) is False


@pytest.mark.asyncio
async def test_que_hay_adds_new_facts_and_drops_repeat(monkeypatch):
    """«que hay en el evento?», когда «es una noche…» и «Van 30…» уже звучали: повтор убираем, добавляем новое."""
    import knowledge
    monkeypatch.setattr(at.interes, "evento_vigente", lambda settings: True)
    dicho = ["Es una noche para conocer en persona a mujeres eslavas solteras que buscan una relación seria.",
             "Van 30 mujeres eslavas solteras y 30 hombres solteros."]
    monkeypatch.setattr(at, "_turnos_bot", lambda mem: [dicho])

    async def recs():
        return [{"id": "event_what", "contenido_es": dicho[0]}, {"id": "event_attendees", "contenido_es": dicho[1]},
                {"id": "event_includes", "contenido_es": "Incluye bebida de bienvenida y botanas."},
                {"id": "event_same_intention", "contenido_es": "Todos van con la misma intención: conocer a alguien."}]
    monkeypatch.setattr(knowledge, "records", recs)
    t = SimpleNamespace(ruta="evento", settings={}, texto="que hay en el evento?", mem={})
    out = await at.con_valor_evento(t, ["es una noche para conocer en persona a mujeres eslavas solteras que buscan "
                                        "una relación seria.", "te dejo unas fotos"])
    texto = " ".join(out).lower()
    assert "es una noche" not in texto
    assert "bebida de bienvenida" in texto and "misma intención" in texto
    assert out[-1] == "te dejo unas fotos"
    assert at.manda_fotos("que hay en el evento?", False, False, {}) is True
