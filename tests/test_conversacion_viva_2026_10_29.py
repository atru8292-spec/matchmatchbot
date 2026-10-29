"""Бот ведёт разговор как Аня (задача владелицы 2026-10-29, живой тест …8880): модель знает состояние лида
(estado_lead), отвечает живо и мягко двигает к следующему шагу своими словами; её тексты — когда шаг впервые;
обещания звонка, записи и времени до анкеты и фото к лиду не уходят (повтор генерации, потом запасной ответ).
Модель и календарь — заглушки, фразы лида — из живого теста и придуманные."""
from __future__ import annotations

import pytest

import agenda
import agente
import antirepeticion
import servicio
from tests import agenda_stub
from tests.test_agente_2026_10_26 import dialogo, en_agencia, r, ya_saludo
from tests.test_rag_e2e import all_text

ANKETA = servicio.ANKETA
DATOS = {"is_single", "age", "profession"}


def _cal():
    return agenda_stub.Calendario.ultimo


def _sin_promesa(textos: list[str]) -> bool:
    return not any(agente.promete_llamada(t) for t in textos)


def _pide_datos(textos: list[str]) -> set[str]:
    return set().union(*[antirepeticion.slots_preguntados(t) for t in textos] or [set()]) & DATOS


GUION_VIVO = {
    "De qué países": [("buscar", "de dónde son las mujeres"),
                      r(["Son de Rusia, Ucrania y Bielorrusia 😊", "¿Y tú a qué te dedicas?"])],
    "dónde viven": [("buscar", "dónde viven las mujeres"),
                    r(["Muchas ya viven en el extranjero y otras siguen en sus países. Los detalles te los platico "
                       "en la llamada 😊", "¿Y tú a qué te dedicas?"])],
    "edades": [("buscar", "edad de las mujeres"),
               r(["Buscamos según la edad que tú prefieres. En la base tenemos unas 6,000 mujeres, y si ahí no está "
                  "quien buscas, buscamos también fuera.", "¿Y a qué te dedicas tú?"])],
    "Argentina": [r(["Claro, también ayudamos a hombres de otros países 😊", "Cuéntame, ¿cuántos años tienes?"])],
    "hagamos": [r(["Agendamos la llamada.", "Te aviso la hora en un momento."], acepta_llamada=True),
                r(["¡Claro! Con gusto 😊", "Antes platícame un poco, ¿eres soltero y a qué te dedicas?"])],
}


async def _vivo(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, guion=GUION_VIVO)
    out = [await d.say("Hola, quiero conocer mujeres rusas, busco pareja")]
    for t in ("De qué países son las chicas?", "Y dónde viven, aquí en México?", "Qué edades tienen?",
              "Soy de Argentina, igual se puede?", "Si, hagamos la llamada"):
        out.append(await d.say(t))
    return d, g, [all_text(x) for x in out]


# ───────────────────────── живой диалог целиком ─────────────────────────

@pytest.mark.asyncio
async def test_live_dialog_whole(monkeypatch):
    d, g, turnos = await _vivo(monkeypatch)
    saludo, origen, donde, edades, argentina, llamada = turnos
    assert saludo[-1] == ANKETA
    # после её анкеты два ответа без нового вопроса о данных; потом — недостающее своими словами, не в каждом ответе
    assert origen == ["Son de Rusia, Ucrania y Bielorrusia 😊"]
    assert not _pide_datos(donde) and donde[0].startswith("Muchas ya viven")
    assert edades[-1] == "¿Y a qué te dedicas tú?" and "6,000" in edades[0]
    assert argentina == ["Claro, también ayudamos a hombres de otros países 😊"]
    # «Si, hagamos la llamada» до анкеты: модель пообещала время — повтор с поправкой, обещание не ушло
    assert llamada == ["¡Claro! Con gusto 😊", "Antes platícame un poco, ¿eres soltero y a qué te dedicas?"]
    assert d.model_calls.count("Si, hagamos la llamada") == 2 and not _cal().created
    for t in turnos[1:]:
        assert _sin_promesa(t) and ANKETA not in t                        # анкета дословно — один раз
        assert not any(x.startswith("Las mujeres de la agencia") for x in t)
    # нет двух одинаковых формулировок подряд
    planos = [x for t in turnos for x in t]
    assert all(not antirepeticion.es_repeticion(b, [a]) for a, b in zip(planos, planos[1:]))
    # модель знала, чего не хватает и можно ли звонок
    est = g.contextos[-1]["estado_lead"]
    assert est["llamada"].startswith("todavía no") and "su edad" in est["falta"] and "sus fotos" in est["falta"]
    assert est["preguntaste_en_tu_ultimo_mensaje"] == []


@pytest.mark.asyncio
async def test_live_dialog_retry_fails_fallback(monkeypatch):
    """Повтор снова обещает — запасной ответ: «¡Claro! 😊» и только недостающее."""
    guion = {**GUION_VIVO, "hagamos": [r(["Agendamos la llamada."], acepta_llamada=True),
                                       r(["Va, te marco mañana a las 11."])]}
    d, g = dialogo(monkeypatch, {"interest": "agency", "age": 41}, guion=guion)
    en_agencia(d)
    d._add("lead", "tengo 41")
    d._add("anna", "¡Gracias! 😊")
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res) == [agenda.CLARO, " ".join(servicio.preguntas_faltantes(["is_single", "profession"]))]
    assert not _cal().created


# ───────────────────────── согласие на звонок по шагам ─────────────────────────

@pytest.mark.asyncio
async def test_consent_before_anketa_first_time_her_anketa(monkeypatch):
    """Анкету ещё не задавали: её анкета дословно (шаг впервые), модель — только короткий ответ."""
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"hagamos": [r(["Claro, con gusto 😊", "¿Cuántos años tienes?"])]})
    ya_saludo(d)
    d._add("lead", "cuánto cuesta el servicio?")
    d._add("anna", servicio.PRECIO)
    d._add("anna", agente.INVITA_PRECIO)
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res) == ["Claro, con gusto 😊", ANKETA] and not _cal().created
    assert "aviso" in g.contextos[-1]


@pytest.mark.asyncio
async def test_consent_after_anketa_without_photo(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "ingeniero"},
                   guion={"hagamos": [r(["Claro 😊 Te aviso la hora en un momento."])]})
    en_agencia(d)
    d._add("lead", "Soltero, 40, ingeniero")
    d._add("anna", "¡Gracias! 😊")
    res = await d.say("Si, hagamos la llamada")
    t = all_text(res)
    assert t[-1] == servicio.FOTOS and _sin_promesa(t) and not _cal().created
    assert g.contextos[-1]["estado_lead"]["falta"] == ["sus fotos"]


@pytest.mark.asyncio
async def test_consent_after_photo_already_asked_own_words(monkeypatch):
    """FOTOS уже звучал раньше (не в прошлом ответе) — модель просит фото своими словами, её текст не повторяется."""
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "ingeniero"},
                   guion={"hagamos": [r(["Claro 😊", "Me mandas unas fotos tuyas por aquí?"])]})
    en_agencia(d)
    d._add("lead", "Soltero, 40, ingeniero")
    d._add("anna", servicio.FOTOS)
    d._add("lead", "ok, ¿y cuánto dura la llamada?")
    d._add("anna", "Dura unos 30 minutos 😊")
    d._add("lead", "¿y de dónde son las chicas?")
    d._add("anna", "Son de Rusia, Ucrania y Bielorrusia 😊")
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res) == ["Claro 😊", "Me mandas unas fotos tuyas por aquí?"] and not _cal().created


@pytest.mark.asyncio
async def test_consent_after_anketa_and_photo_time_offered(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "ingeniero",
                                 "photo_received": True},
                   guion={"hagamos": [r(["¡Claro! 😊", "Te aviso la hora en un momento."], acepta_llamada=True)]})
    en_agencia(d)
    d._add("lead", "Soltero, 40, ingeniero")
    d._add("anna", servicio.FOTOS)
    d._add("lead", "[photo received]", {"content_type": "photo"})
    d._add("anna", "¡Gracias por las fotos! 😊")
    res = await d.say("Si, hagamos la llamada")
    t = all_text(res)
    # время предлагает код; «te aviso la hora» модели рядом со временем не идёт
    assert t[-1].startswith("Estás disponible ") and res["agenda"]["paso"] == "oferta"
    assert not any("te aviso" in x.lower() for x in t)
    assert g.contextos[-1]["estado_lead"]["llamada"].startswith("se puede")


# ───────────────────────── рассказал о себе посреди вопросов ─────────────────────────

@pytest.mark.asyncio
async def test_lead_tells_about_himself_mid_questions(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"ingeniero": [("buscar", "de dónde son los clientes"),
                                        r(["La mayoría de nuestros clientes son de México, Estados Unidos y Europa.",
                                           "Y tú, ¿eres soltero?"], extracted={"age": 45, "profession": "ingeniero"})]})
    en_agencia(d)
    d._add("lead", "De qué países son las chicas?")
    d._add("anna", "Son de Rusia, Ucrania y Bielorrusia 😊")
    res = await d.say("Soy ingeniero, tengo 45. Y sus clientes de dónde son?")
    t = all_text(res)
    # ответ на вопрос и только недостающее своими словами; возраст и профессию не переспрашивает
    assert t[-1] == "Y tú, ¿eres soltero?" and _pide_datos(t) == {"is_single"}
    assert _sin_promesa(t) and ANKETA not in t


# ───────────────────────── сами проверки ─────────────────────────

@pytest.mark.parametrize("x", ["Agendamos la llamada.", "Te aviso la hora en un momento.", "Te marco mañana.",
                               "¿A qué hora te queda?", "Hablamos mañana a las 11 por videollamada.",
                               "Estás disponible el martes?"])
def test_promise_detected(x):
    assert agente.promete_llamada(x)


@pytest.mark.parametrize("x", ["Eso te lo platico en la llamada 😊", "Es el miércoles 18 de noviembre, a las 8:30 PM.",
                               "La llamada es gratis y dura 30 minutos.", "Son de Rusia, Ucrania y Bielorrusia 😊"])
def test_not_a_promise(x):
    assert not agente.promete_llamada(x)


def test_fact_texts_without_office_tone():
    from tests.test_agente_2026_10_26 import BY
    assert BY["agency_women_origin"]["contenido_es"] == "Son de Rusia, Ucrania y Bielorrusia."
    edades = BY["agency_women_ages"]["contenido_es"]
    assert "6,000" in edades and "si hace falta" not in edades and "fuera de ella" in edades
    assert "Con gusto" not in BY["agency_about"]["contenido_es"] and "180" in BY["agency_about"]["contenido_es"]
    assert "30 minutos" in BY["agency_call_duration"]["contenido_es"]
    assert "Te platico" not in BY["agency_women_location"]["contenido_es"]
    from scripts import update_facts_2026_10_29 as sc
    assert set(sc.FACT_IDS) == {"agency_women_ages", "agency_women_origin", "agency_women_location", "agency_about",
                                "agency_call_duration"}


# ───────────────────────── ревью 2026-10-29 ─────────────────────────

@pytest.mark.asyncio
async def test_fallback_not_right_after_same_question(monkeypatch):
    """Анкету только что спросили, лид просит звонок и спрашивает цену, модель дважды обещает — анкета не повторяется,
    обещание не уходит, её фраза о цене остаётся."""
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"cuesta": [r(["Agendamos la llamada."]), r(["Va, te marco mañana."])]})
    en_agencia(d)
    res = await d.say("Sí, hagamos la llamada. ¿Cuánto cuesta?")
    t = all_text(res)
    assert ANKETA not in t and _sin_promesa([x for x in t if x != servicio.PRECIO]) and servicio.PRECIO in t
    assert agente.INVITA_PRECIO not in t and not _cal().created


@pytest.mark.asyncio
async def test_fallback_after_anketa_asked_earlier_uses_short_questions(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"hagamos": [r(["Agendamos la llamada."]), r(["Te marco mañana."])]})
    en_agencia(d)
    d._add("lead", "De qué países son las chicas?")
    d._add("anna", "Son de Rusia, Ucrania y Bielorrusia 😊")
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res) == [agenda.CLARO, servicio.P_SOLTERO + " " + servicio.P_EDAD_PROFESION]


@pytest.mark.parametrize("x", ["Nos vemos el sábado a las 7 pm 😊", "¿Cuándo puedes mandarme tus fotos?",
                               "Para agendar la llamada primero platícame de ti", "Por la mañana es más tranquilo."])
def test_review_not_a_promise(x):
    assert not agente.promete_llamada(x)


@pytest.mark.parametrize("x", ["Te confirmo mañana.", "Quedamos el jueves.", "Te agendo para el lunes.", "Coordinamos luego."])
def test_review_promise_detected(x):
    assert agente.promete_llamada(x)


def test_reader_profession_with_marca_word():
    import memory
    assert memory.responde_slot("profession", "Abogado, trabajo en una marca de ropa", True)
    assert not memory.responde_slot("profession", "Si, hagamos la llamada", True)
    assert not memory.responde_slot("is_single", "Si, hagamos la llamada", True)


@pytest.mark.asyncio
async def test_live_run_anketa_asked_three_times_call_not_silent(monkeypatch):
    """Живой прогон 2026-10-29: анкету спросили трижды (её текст и два раза своими словами), лид просит звонок —
    не тишина: модель отвечает и спрашивает недостающее, без обещания времени."""
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"hagamos": [r(["¡Claro! 😊", "Antes cuéntame, ¿cuántos años tienes?"])]})
    en_agencia(d)
    for lead_t, anna_t in (("De qué países son las chicas?", "Son de Rusia, Ucrania y Bielorrusia."),
                           ("Y dónde viven?", "Por cierto, ¿eres soltero y a qué te dedicas?"),
                           ("Qué edades tienen?", "Buscamos según la edad que prefieres."),
                           ("Soy de Argentina, igual se puede?", "Claro, también ayudamos a hombres de otros países 😊 "
                                                                 "¿Y tú eres soltero y a qué te dedicas?")):
        d._add("lead", lead_t)
        d._add("anna", anna_t)
    res = await d.say("Si, hagamos la llamada")
    assert res["action"] == "respond" and all_text(res) == ["¡Claro! 😊", "Antes cuéntame, ¿cuántos años tienes?"]
    assert not _cal().created
