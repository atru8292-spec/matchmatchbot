"""Решения владелицы 2026-11-03: следующий шаг в каждом ответе модели (сценарии docs/scenarios_agent.md — ответ без шага
считается ошибкой, кроме исключений), «на звонке» не чаще раза в три ответа, вопросы без ответа подряд, возражения
подряд, роботное из прогонов. Модель — заглушка по сценарию."""
from __future__ import annotations

from datetime import datetime

from unittest.mock import AsyncMock

import pytest

import db

import agente_tools as at
import servicio
from tests.test_agencia_modelo_2026_10_26 import VENTANAS
from tests.test_agente_tools_2026_10_31 import AJ, CALIF, SALUDO, agencia, dialogo, fin
from tests.test_rag_e2e import all_text

EVENTO = {"interest": "event", "name": "Rodrigo", "is_single": True, "age": 38, "profession": "ingeniero"}
SIN_FOTO = {"interest": "agency", "is_single": True, "age": 40, "profession": "arquitecto"}
SALUDO_EV = ["Hola, soy Anna, fundadora de Match Match Agency 🤍",
             "El 18 de noviembre tenemos Slavic-Latino Connect Night en Polanco, CDMX. Esta vez es una noche de máscaras 🎭",
             "Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍"]


def _tiene_paso(d, res) -> bool:
    t = at.Turno(d.lead, {"prior": []}, "", "servicio", AJ, [], None)
    return at.tiene_paso(t, all_text(res)) or any("Estás disponible" in b for b in all_text(res))   # оферта часа


# (контекст, сообщение лида, ответ модели без шага) — сценарии агентства, ивента и особые из docs/scenarios_agent.md
CASOS = [
    ("anketa", "Vamos a cenar. Que opinas ?", "jaja gracias 😊 yo aqui solo hago el match, el tuyo esta entre las chicas que te voy a presentar 😉"),
    ("anketa", "estas soltera o casada?", "jaja aqui la que busca pareja no soy yo 😄"),
    ("anketa", "de donde eres?", "soy de rusia 😊"),
    ("anketa", "no eres Anya?", "soy yo, Anna, matchmaker de Match Match 😊"),
    ("anketa", "y cuantos años tienes tu?", "jaja eso es secreto 😄"),
    ("anketa", "De qué países son las chicas?", "son de rusia, ucrania y bielorrusia"),
    ("anketa", "¿cuánto tiempo dura la llamada?", "unos 45 minutos"),
    ("anketa", "¿Cómo estás?", "muy bien, gracias 😊"),
    ("anketa", "Q linda mirada", "jaja gracias 😊"),
    ("anketa", "soy argentino y igual se puede?", "si claro"),
    ("anketa", "Vivo en Monterrey", "claro, también trabajamos con hombres de otras ciudades"),
    ("anketa", "¿es real esto?", "si, llevamos varios años y más de 180 parejas"),
    ("anketa", "¿Cómo funciona?", "es una búsqueda personalizada: te presento mujeres según lo que buscas"),
    ("anketa", "Lo voy a pensar", "claro, no hay prisa"),
    ("anketa", "No tengo mucho tiempo", "te entiendo"),
    ("anketa", "no se si funciona", "te entiendo, es normal dudar"),
    ("sin_foto", "Ok gracias", "claro"),
    ("sin_foto", "Quiero una mujer que esté dispuesta a venirse a vivir conmigo a Ensenada", "si, es posible 😊"),
    ("sin_foto", "Vivo con mi mamá y soy algo tímido", "ah ok"),
    ("sin_foto", "las chicas son católicas?", "eso lo vemos en la llamada 😊"),
    ("sin_foto", "¿De qué edades son las chicas?", "depende de lo que busques"),
    ("calif", "ok", "claro"),
    ("calif", "¿Cuánto dura la llamada?", "unos 45 minutos"),
    ("calif", "gracias por la info", "a ti 😊"),
    ("evento", "¿Cómo hay que ir vestido?", "elegante, la máscara te la damos"),
    ("evento", "Me encanta la idea del evento", "que bueno!"),
    ("evento", "Cada cuando hacen estos eventos?", "mas o menos cada mes"),
    ("evento", "¿Dónde viven las chicas del evento?", "en CDMX o cerca"),
]


def _prep(d, ctx):
    if ctx == "evento":
        d._add("lead", "Hola, quiero info del evento")
        for b in SALUDO_EV:
            d._add("anna", b)
        d._add("lead", "Me llamo Rodrigo, soltero, 38, ingeniero")
        d._add("anna", "Muchas gracias! Y por último, mándame unas fotos de ti por favor")
        d._add("lead", "ok")
        d._add("anna", "claro 😊")
    else:
        agencia(d)
        if ctx in ("sin_foto", "calif"):
            d._add("lead", "Soltero, 40 años, soy arquitecto")
            d._add("anna", servicio.FOTOS)
            d._add("lead", "listo")
            d._add("anna", "claro 😊")
        if ctx == "calif":
            d._add("lead", "[photo received]")
            d._add("anna", "¡Gracias por las fotos! 😊")
            d._add("anna", servicio.INVITACION)
            d._add("lead", "lo pienso")
            d._add("anna", "claro, no hay prisa")


@pytest.mark.parametrize("ctx,texto,sin_paso", CASOS)
@pytest.mark.asyncio
async def test_every_answer_has_next_step(monkeypatch, ctx, texto, sin_paso):
    lead = {"evento": EVENTO, "sin_foto": SIN_FOTO, "calif": CALIF}.get(ctx, {"interest": "agency"})
    clave = texto[:12]
    d, g = dialogo(monkeypatch, lead, {clave: [fin([sin_paso])]})
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={**AJ, **VENTANAS}))
    _prep(d, ctx)
    res = await d.say(texto)
    t = all_text(res)
    assert t and t[0].lower().startswith(sin_paso.lower()[:10]), t
    if at.charla(texto):
        # 2026-11-26 (владелица): на болтовню («¿cómo estás?», комплимент) — по-человечески, ничего не продавать
        assert not any(at._pide_datos(b, set(at._DATOS)) for b in t), t
        return
    if ctx == "anketa":
        # анкету только что спросили (приветствие) — снова её не просим, а шагом раньше был «что для тебя важно в
        # паре»; 2026-11-29 (владелица): у Ани такой фразы нет — убран, ответ без шага
        assert not any(at._LIGERA_RE.search(b) for b in t), t
        return
    assert _tiene_paso(d, res), f"нет шага: {t}"
    assert any("siguiente paso" in c for c in g.correcciones)          # самопроверка просила шаг


@pytest.mark.asyncio
async def test_no_step_needed_when_call_booked_and_link_sent(monkeypatch):
    when = datetime.fromisoformat("2026-10-27T12:00:00-06:00")
    d, g = dialogo(monkeypatch, {**CALIF, "videocall_event_id": "ev1", "videocall_at": when, "email": "c@x.com"},
                   {"gracias": [fin(["nos vemos el martes 😊"])]})
    agencia(d)
    res = await d.say("gracias, ahí estaré")
    assert all_text(res) == ["nos vemos el martes 😊"] and not g.correcciones


# ── «на звонке» не чаще раза в три ответа; вопросы без ответа подряд ──

DIFIERE = "eso lo vemos en la llamada 😊 podemos encontrarte una chica que cumpla con todo lo que buscas. me mandas tus fotos?"
CONTRA = "depende de lo que busques 😊 y para ti que es lo mas importante?"


@pytest.mark.asyncio
async def test_four_nonstandard_questions_call_once_and_alert(monkeypatch):
    preguntas = ["las chicas tienen hijos?", "son religiosas?", "son altas?", "les gusta cocinar?"]
    guion = {p[:10]: [fin([DIFIERE], sin_dato=[p]), fin([CONTRA], sin_dato=[p])] for p in preguntas}
    d, g = dialogo(monkeypatch, SIN_FOTO, guion)
    _prep(d, "sin_foto")
    salidas = []
    for p in preguntas:
        res = await d.say(p)
        salidas.append(res)
    textos = [all_text(r) for r in salidas]
    llamadas = [i for i, t in enumerate(textos) if any(at.difiere_a_llamada(b) for b in t)]
    assert llamadas and all(b - a >= 3 for a, b in zip(llamadas, llamadas[1:])), textos
    assert any("Ya lo mandaste a la llamada" in c for c in g.correcciones)
    assert not salidas[1].get("muchas_sin_respuesta") and salidas[2].get("muchas_sin_respuesta") == 3
    assert all(r["action"] == "respond" and all_text(r) for r in salidas)       # без тишины
    assert all(_tiene_paso(d, r) for r in salidas)


@pytest.mark.asyncio
async def test_three_objections_not_closed_by_call_each_time(monkeypatch):
    dudas = ["no se si funciona", "lo voy a pensar", "no tengo tiempo ahorita"]
    guion = {x[:8]: [fin([DIFIERE]), fin(["te entiendo 😊 es una búsqueda hecha a mano, y tu que buscas en una mujer?"])]
             for x in dudas}
    d, g = dialogo(monkeypatch, SIN_FOTO, guion)
    _prep(d, "sin_foto")
    textos = [all_text(await d.say(x)) for x in dudas]
    con_llamada = [t for t in textos if any(at.difiere_a_llamada(b) for b in t)]
    assert len(con_llamada) <= 1, textos


@pytest.mark.asyncio
async def test_preference_saved_with_guardar_dato():
    t = at.Turno({"interest": "agency"}, {"prior": []}, "que tengan entre 30 y 40", "servicio", AJ, [], None)
    assert await t.guardar_dato("busca", "edad 30-40") == {"ok": True}
    assert t.busca == ["edad 30-40"]


@pytest.mark.asyncio
async def test_preference_goes_to_rag_estado(monkeypatch):
    d, g = dialogo(monkeypatch, SIN_FOTO, {"edad": [("tool", "guardar_dato", {"campo": "busca", "valor": "edad 30-40"}),
                                                    fin(["va, la busqueda es segun eso 😊 me mandas unas fotos tuyas?"])]})
    _prep(d, "sin_foto")
    await d.say("que tengan entre 30 y 40 de edad")
    assert d.lead["rag_estado"]["busca"] == ["edad 30-40"]


# ── роботное из прогонов (задача 3) ──

def _t(texto, lead=None, prior=None, saludo=None, settings=None, ruta="servicio"):
    t = at.Turno({"interest": "agency", **(lead or {})}, {"prior": prior or []}, texto, ruta, settings or AJ, [], None)
    t.saludo = list(saludo or [])
    return t


def test_jaja_gracias_only_after_compliment():
    assert any("cumplido" in n for n in at.tono(_t("¿y cuánto cuesta?"), ["Jaja gracias 😊 cuesta…"]))
    assert not any("cumplido" in n for n in at.tono(_t("Q linda mirada"), ["Jaja gracias 😊 y tu a que te dedicas?"]))
    assert not any("cumplido" in n for n in at.tono(_t("vamos a cenar?"), ["jaja gracias 😊 yo aqui solo hago el match"]))


def test_como_estas_must_be_answered():
    assert any("cómo estás" in n for n in at.tono(_t("Hola Anna ¿Cómo estás?"), ["eres soltero?"]))
    assert not any("cómo estás" in n for n in at.tono(_t("Hola Anna ¿Cómo estás?"), ["muy bien, gracias 😊 y tu?"]))


@pytest.mark.parametrize("b", ["Te gustaría conocer más sobre el evento?", "¿Qué te haría decidirte por el servicio?",
                               "¿Quieres que te cuente cómo funciona?", "Te aviso del próximo evento con tiempo",
                               "Perfecto, ya lo tengo", "avísame cuando puedas"])
def test_selling_and_tails_flagged(b):
    assert at.tono(_t("ok"), [b])


def test_greeting_paraphrase_flagged():
    b = ("somos una agencia boutique de matchmaking y trabajamos con hombres mexicanos que quieren conocer mujeres de "
         "Rusia, Ucrania y Bielorrusia con un proceso personalizado")
    prior = [{"sender": "anna", "text": servicio.BIENVENIDA, "meta": {}}]
    assert any("Ya te presentaste" in n for n in at.tono(_t("y como funciona?", prior=prior), [b]))
    assert not any("Ya te presentaste" in n for n in at.tono(_t("y como funciona?", prior=prior), ["te presento a mano 😊"]))


def test_two_long_texts_flagged():
    t = _t("Hola, soy la asistente del Sr. Ramírez, cómo funciona?", saludo=[servicio.BIENVENIDA])
    largo = next(x for x in at._textos()["como_funciona"] if len(x) > 200) if any(
        len(x) > 200 for x in at._textos()["como_funciona"]) else servicio.BIENVENIDA
    assert any("texto largo de Anna" in n for n in at.revisar(t, [largo], {}))


def test_event_theme_once_with_tokens_in_greeting():
    s = {**AJ, "event_theme_phrase": "Esta vez es una noche de máscaras 🎭"}
    t = _t("cuánto cuesta y a qué hora empieza?", lead={"interest": "event"}, ruta="evento", settings=s,
           saludo=["El 18 de noviembre tenemos Slavic-Latino Connect Night en Polanco, CDMX. [event_theme_phrase]"])
    assert at.quitar_repetido(t, ["el boleto cuesta $6,000 MXN.", "empieza a las 8:30 pm. es una noche de máscaras 🎭"]) \
        == ["el boleto cuesta $6,000 MXN.", "empieza a las 8:30 pm."]


@pytest.mark.asyncio
async def test_his_free_hour_offered_not_another(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF, {"a las 3": [fin(["Estás disponible lunes 26 de octubre a las 1:00 PM, hora de Ciudad de México?"]),
                                                     ("tool", "reservar", {"slot": "2026-10-26T15:00:00-06:00"}),
                                                     fin(["listo"])]})
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={**AJ, **VENTANAS}))
    agencia(d)
    d._add("anna", servicio.INVITACION)
    res = await d.say("Sí, hoy a las 3")
    assert g.contextos[0]["su_hora"]["libre"] is True
    assert any("está libre" in c for c in g.correcciones) and res.get("agenda")


@pytest.mark.asyncio
async def test_para_que_llamada_her_text_ready(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF, {"para qué": [fin(list(servicio.PARA_QUE_LLAMADA))]})
    agencia(d)
    d._add("anna", servicio.INVITACION)
    await d.say("¿y para qué es la llamada?")
    assert "para_que_llamada" in g.contextos[0]["textos_de_anna_para_este_paso"]


def test_ticket_link_in_agency_without_question_flagged():
    t = _t("y cómo funciona?", settings={**AJ, "event_link": "https://x.com/boleto"})
    assert any("boleto" in n for n in at.revisar(t, ["aquí está el link https://x.com/boleto"], {}))


def test_fallback_without_inverted_claro():
    import inspect
    assert '"¡Claro! 😊"' not in inspect.getsource(at.respaldo)


def test_short_missing_question_is_step_not_repeat():
    falta = {"is_single", "age", "profession"}
    assert at.pregunta_corta("jaja gracias 😊 yo aqui solo hago el match 😉 platicame de ti, eres soltero?", falta)
    assert not at.pregunta_corta(servicio.ANKETA, falta)


# ── по ревью 2026-11-03 ──

def test_farewell_no_step_and_objection_no_call_by_code():
    assert at.paso_exento(_t("no gracias")) and at.paso_exento(_t("ya no me interesa"))
    assert not at.paso_exento(_t("ok gracias"))


@pytest.mark.asyncio
async def test_his_hour_refused_or_asked_not_forced(monkeypatch):
    for texto in ("no puedo hoy a las 3", "¿puedo hoy a las 3?", "hoy a las 3 tengo junta"):
        d, g = dialogo(monkeypatch, CALIF, {"a las 3": [fin(["ok, te propongo otra: Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?"])]})
        monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={**AJ, **VENTANAS}))
        agencia(d)
        d._add("anna", servicio.INVITACION)
        await d.say(texto)
        assert "su_hora" not in g.contextos[0], texto


@pytest.mark.asyncio
async def test_many_unanswered_alert_once(monkeypatch):
    preguntas = ["tienen hijos?", "son religiosas?", "son altas?", "cocinan?", "bailan?"]
    d, g = dialogo(monkeypatch, SIN_FOTO, {p[:6]: [fin([CONTRA], sin_dato=[p])] for p in preguntas})
    _prep(d, "sin_foto")
    alerts = [bool((await d.say(p)).get("muchas_sin_respuesta")) for p in preguntas]
    assert alerts == [False, False, True, False, False]


def test_rebooking_without_reservar_still_flagged():
    t = _t("podemos moverla a las 5?", lead={**CALIF, "videocall_event_id": "ev1"})
    assert any("NO está agendada" in n or "sin reservar" in n for n in at.revisar(t, ["listo, ya quedó a las 5 pm 😊"], {}))
    assert not any("NO está agendada" in n or "sin reservar" in n for n in at.revisar(t, ["nos vemos el martes 😊"], {}))


def test_data_question_ceiling():
    prior = []
    for _ in range(3):
        prior += [{"sender": "lead", "text": "ok", "meta": {}}, {"sender": "anna", "text": "eres soltero?", "meta": {}},
                  {"sender": "lead", "text": "jaja", "meta": {}}, {"sender": "anna", "text": "claro 😊", "meta": {}}]
    t = _t("ya", prior=prior)
    assert at.insiste_datos(t, {"is_single"})


# ── по живому прогону 2026-11-03 (вечер) ──

def test_double_thanks_dropped():
    t = _t("soy abogado")
    assert at.quitar_repetido(t, ["muchas gracias!", servicio.FOTOS]) == [servicio.FOTOS]


@pytest.mark.parametrize("b", ["la mayoría de las chicas tienen hijos 😊", "todas son católicas",
                               "casi todas cocinan muy bien", "muchas miden más de 1.70"])
def test_concrete_claims_about_women_flagged(b):
    notas = at.revisar(_t("las chicas tienen hijos?"), [b], {})
    assert any("cómo son las chicas" in n or "religión" in n or "cifras" in n for n in notas), notas


@pytest.mark.parametrize("b", ["algunas chicas si tienen hijos y otras no, depende de lo que tu busques 😊 y tu que prefieres?",
                               "puede haber chicas religiosas, depende de cada una 😊 y tu que prefieres?",
                               "depende de cada chica 😊 para ti es importante la estatura?"])
def test_hedges_with_question_allowed(b):
    notas = at.revisar(_t("las chicas tienen hijos?"), [b], {})
    assert not any("cómo son las chicas" in n or "religión" in n for n in notas), notas


def test_registro_and_call_on_objection_and_how_it_works():
    assert at.tono(_t("ok"), ["si quieres seguimos con tu registro, mandame tus fotos"])
    assert any("duda" in n for n in at.tono(_t("no se si esto funciona"), ["ah ok, podemos platicarlo en una llamada mañana?"]))
    assert any("cómo funciona" in n for n in at.tono(_t("cómo funciona?"), ["eso lo vemos en la llamada 😊"]))
