"""Нестандартные ситуации из живых переписок (решения владелицы 2026-11-03) и стиль Ани: распознавание, тишина с
причиной до модели, подсказки модели, «¿» и «¡» у пузырей бота, голосовое без расшифровки, друг не спутник."""
from __future__ import annotations

import pytest

import agente_tools as at
import ai_conversation as rag
import filters
import servicio
import situaciones as S
from tests.test_agente_tools_2026_10_31 import CALIF, agencia, dialogo, fin
from tests.test_rag_e2e import all_text


# ── распознавание (реальные фразы из dialogs.json) ──

@pytest.mark.parametrize("t", ["Vamos a cenar.  Que opinas ?", "Quiero conocerte a ti", "Te puedo invitar a salir?",
                               "Gustas ser mi amiga?", "Lunes podrias presencial un cafe?",
                               "que podría hacer para tener una cita contigo?"])
def test_cita_yes(t):
    assert S.cita_con_anna(t)


@pytest.mark.parametrize("t", ["Me gustaria conocer una buena mujer", "quiero conocer a una chica rusa", "vamos a ver",
                               "podemos hacer la llamada mañana"])
def test_cita_no(t):
    assert not S.cita_con_anna(t)


@pytest.mark.parametrize("t", ["había una chica, se llamaba Dana. Nunca tuve su contacto. Es posible tenerlo ?",
                               "me pasas el número de Ekaterina?", "Aún que este número de Ekaterina no funciona :(",
                               "podrías darle mis datos a chicas que estén en mi misma situación"])
def test_contacto_chica_yes(t):
    assert S.contacto_chica(t)


@pytest.mark.parametrize("t", ["me pasas el número de cuenta?", "el número de teléfono de ustedes",
                               "cual es el contacto de la agencia"])
def test_contacto_chica_no(t):
    assert not S.contacto_chica(t)


def test_no_lead_kinds():
    assert S.no_es_lead("Gracias por comunicarte con Templados HP. Deja tu mensaje y me comunicare contigo.") \
        == "автоответ другого бизнеса"
    assert S.no_es_lead("Hola, soy mujer, también haces match a mujeres mexicanas?") == "пишет женщина"
    assert S.no_es_lead("Gana dinero desde casa con nuestra inversión segura") == "реклама или спам"
    assert S.no_es_lead("Hola, soy Juan, busco pareja") is None


@pytest.mark.parametrize("fn,t", [(S.documentos, "me puedes dar factura con IVA?"), (S.documentos, "necesito llevar pasaporte?"),
                                  (S.pago_partes, "puedo dar un anticipo y el resto después?"),
                                  (S.pago_partes, "se puede a meses sin intereses?"), (S.pago_partes, "te pago la próxima semana"),
                                  (S.sexual, "mandame una foto tuya"), (S.sexual, "busco algo casual"),
                                  (S.ciudad, "Me aconsejas hospedarme por algún hotel cerca?"),
                                  (S.ciudad, "qué restaurante bueno recomiendas por Polanco?"),
                                  (S.asistente, "Hola, soy la asistente del Sr. López"),
                                  (S.recomienda_amigo, "quiero comprar un boleto para mi amigo"),
                                  (S.recomienda_amigo, "tengo un amigo que le interesa")])
def test_kinds_yes(fn, t):
    assert fn(t)


@pytest.mark.parametrize("fn,t", [(S.pago_partes, "tengo 50 años"), (S.pago_partes, "pago con tarjeta"),
                                  (S.ciudad, "estoy en el hotel ahorita"), (S.ciudad, "voy saliendo de un restaurante"),
                                  (S.sexual, "busco una relación seria"), (S.documentos, "soy abogado")])
def test_kinds_no(fn, t):
    assert not fn(t)


def test_opinion_evento():
    assert S.opinion_evento("Hola Ana, solo para saludarte y felicitarte por tu evento, me la pasé increíble.")
    assert S.opinion_evento("la pasé muy bien, conocí a una chica interesante", invitado=True)
    assert not S.opinion_evento("la pasé muy bien esta semana", invitado=False)
    assert S.opinion_urgente("no me gustó la música") and S.opinion_urgente("cuándo es el próximo?")
    assert not S.opinion_urgente("me la pasé increíble, gracias")


# ── тишина до модели: ручной режим и алерт (как остальные опасные темы) ──

@pytest.mark.parametrize("texto,frase", [
    ("Gracias por comunicarte con Templados HP. Deja tu mensaje.", "Не наш лид"),
    ("Hola, soy mujer, también haces match a mujeres?", "Не наш лид"),
    ("me pasas el número de Ekaterina?", "контакт конкретной девушки"),
    ("me puedes dar factura?", "Фактура, IVA"),
    ("puedo dar un anticipo y el resto después?", "рассрочку"),
    ("Me aconsejas hospedarme por algún hotel cerca?", "отели, рестораны"),
    ("mandame una foto tuya", "Сексуальное"),
])
@pytest.mark.asyncio
async def test_silent_situations(monkeypatch, texto, frase):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    agencia(d)
    res = await d.say(texto)
    assert res["action"] == "silent" and not all_text(res) and not g.contextos
    assert frase in rag.silent_alert(res["silent_reason"])


@pytest.mark.asyncio
async def test_date_invite_first_model_second_silent(monkeypatch):
    broma = "jaja gracias 😊 yo aqui solo hago el match, el tuyo esta entre las chicas que te voy a presentar 😉"
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"cenar": [fin([broma, "cuantos años tienes?"])]})
    agencia(d)
    res = await d.say("Vamos a cenar. Que opinas ?")
    assert all_text(res)[0] == broma and "te_invita_a_salir" in g.contextos[0]
    res2 = await d.say("de verdad, quiero conocerte a ti")
    assert res2["action"] == "silent" and "второй раз зовёт" in rag.silent_alert(res2["silent_reason"])


@pytest.mark.asyncio
async def test_assistant_hint_and_alert_once(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"asistente": [fin(["claro! el es soltero? cuantos años tiene?"])],
                                                        "Luis": [fin(["gracias! y a que se dedica?"])]})
    agencia(d)
    res = await d.say("Hola, soy la asistente del Sr. Luis, busca pareja")
    assert "escribe_otra_persona" in g.contextos[-1] and res.get("aviso_tercero")
    res2 = await d.say("soy la asistente del Sr. Luis, tiene 45")
    assert not res2.get("aviso_tercero")                       # алерт Ане — один раз


@pytest.mark.asyncio
async def test_friend_recommendation_reaches_model_not_companion(monkeypatch):
    assert not filters.is_companion_question("quiero comprar un boleto para mi amigo")
    assert filters.is_companion_question("puedo ir con mi amigo?")
    assert filters.is_companion_question("puedo llevar a mi amigo al evento?")
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"amigo": [fin(["gracias! 🤍 pasale mi numero y que me escriba"])]})
    agencia(d)
    res = await d.say("tengo un amigo que le interesa")
    assert "recomienda_a_un_amigo" in g.contextos[0] and all_text(res)[0] == "gracias! 🤍 pasale mi numero y que me escriba"


@pytest.mark.asyncio
async def test_instagram_unclear_gets_preference_hint(monkeypatch):
    d, g = dialogo(monkeypatch, {}, {"instagram": [fin([servicio.PREGUNTA_PREFERENCIA if hasattr(servicio, "PREGUNTA_PREFERENCIA")
                                                        else "que te interesa mas, el evento o la busqueda personalizada?"])]})
    agencia(d)
    await d.say("te vi en instagram, como funciona?")
    assert "no_sabe_que_busca" in g.contextos[0]


# ── стиль ──

@pytest.mark.asyncio
async def test_inverted_marks_removed_from_bot_bubbles_not_hers(monkeypatch):
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"países": [fin(["¡Claro! Son de Rusia, ¿y tú?"])]})
    agencia(d)
    res = await d.say("¿y de qué países son?")      # «где живут» — теперь её факт кодом (2026-11-28), берем другой вопрос
    assert all_text(res)[0] == "Claro! Son de Rusia, y tú?"
    t = at.Turno({"interest": "agency"}, {"prior": []}, "x", "servicio", {}, [], None)
    con = [b for ts in at._textos().values() for b in ts if "¿" in b or "¡" in b]
    assert con and at.sin_invertidos(t, con[:3]) == con[:3]          # её тексты — как есть


def test_prompt_style_and_situations():
    p = at.PROMPT_PATH.read_text(encoding="utf-8")
    for x in ("sin «¿» ni «¡»", "minúscula", "«A ti»", "«si, si es posible»", "jaja eso es secreto",
              "pasale mi numero y que me escriba", "todos los criterios que son importantes para ti", "en nuestra llamada",
              "pregunta_preferencia", "el contacto de una chica"):
        assert x in p, x
    assert "minúscula" in at.REVISION_PROMPT and "«¿» ni «¡»" in at.REVISION_PROMPT


def test_plastic_empathy_flagged():
    t = at.Turno({"interest": "agency"}, {"prior": []}, "vivo con mi mamá", "servicio", {}, [], None)
    assert at.tono(t, ["que bonito que sean tan unidos 😊 y a que te dedicas?"])
    assert not at.tono(t, ["ah ok 😊 y a que te dedicas?"])


# ── голосовое ──

@pytest.mark.asyncio
async def test_voice_not_transcribed_asks_to_write(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    agencia(d)
    res = await d.say("[voice message]")
    assert all_text(res) == [at.AUDIO_FALLO] and not g.contextos
    assert "¿" not in at.AUDIO_FALLO and "¡" not in at.AUDIO_FALLO


def test_no_fact_fallback_owner_rule():
    t = at.Turno({"interest": "agency"}, {"prior": []}, "son católicas?", "servicio", {}, [], None)
    assert at.no_se(t) == "eso lo platicamos en la llamada, todos los criterios que son importantes para ti"
    t2 = at.Turno({"interest": "agency", "videocall_event_id": "ev1"}, {"prior": []}, "son católicas?", "servicio", {}, [], None)
    assert at.no_se(t2) == "eso lo platicamos en nuestra llamada"
    notas = at.revisar(t, ["Sí, todas son católicas."], {})
    assert any("lo ven en la llamada" in n for n in notas)


@pytest.mark.parametrize("fn,t", [
    (S.cita_con_anna, "quiero agendar una cita contigo"), (S.cita_con_anna, "una cita contigo para hablar del servicio"),
    (S.cita_con_anna, "vamos a tomar una llamada"), (S.cita_con_anna, "vamos a salir adelante"),
    (S.contacto_chica, "me pasas el número de WhatsApp?"), (S.contacto_chica, "el instagram de Matchmatch"),
    (S.contacto_chica, "el teléfono de Anna"), (S.contacto_chica, "me pasas el instagram"),
    (S.ciudad, "qué me recomiendas hacer?"), (S.opinion_evento, "¿el evento fue ayer?"),
])
def test_review_false_positives(fn, t):
    assert not fn(t)


def test_crypto_trader_is_a_lead():
    assert S.no_es_lead("soy soltero, 40, invierto en criptomonedas y soy trader de forex") is None


# ── по живому прогону 2026-11-03 ──

@pytest.mark.asyncio
async def test_assistant_first_contact_no_anketa_to_assistant(monkeypatch):
    d, g = dialogo(monkeypatch, {}, {"asistente": [fin(["el es soltero? cuantos años tiene y a que se dedica?"])]})
    res = await d.say("Hola, soy la asistente del Sr. Ramírez. Él busca pareja, ¿cómo funciona?")
    t = all_text(res)
    assert servicio.ANKETA not in t and "Platicame de ti - eres soltero? tu edad? a que te dedicas?" not in t
    assert t[-1] == "el es soltero? cuantos años tiene y a que se dedica?"


@pytest.mark.asyncio
async def test_instagram_first_contact_greeting_and_preference(monkeypatch):
    d, g = dialogo(monkeypatch, {})
    res = await d.say("Hola, te vi en Instagram, cómo funciona esto?")
    t = all_text(res)
    assert t[-1].startswith("Qué te interesa más") and not g.contextos and servicio.BIENVENIDA not in t


def test_online_claim_needs_fact_and_deferral_ok():
    t = at.Turno({"interest": "agency"}, {"prior": []}, "se puede todo en línea?", "servicio", {}, [], None)
    assert any("en línea, visas" in n for n in at.revisar(t, ["si, todo el proceso se puede hacer en línea 😊"], {}))
    assert not any("en línea, visas" in n or "religión" in n for n in at.revisar(
        t, ["eso lo vemos en la llamada 😊 la idea es buscar justo lo que quieres, incluyendo la religión."], {}))


def test_event_start_question_must_be_answered():
    t = at.Turno({"interest": "event"}, {"prior": []}, "a qué hora empieza?", "evento", {"event_start": "8:30 PM"}, [], None)
    assert any("a qué hora empieza" in n for n in at.revisar(t, ["el boleto cuesta $6,000 MXN."], {}))
    assert not any("a qué hora empieza" in n for n in at.revisar(t, ["empieza a las 8:30 PM 😊"], {}))


@pytest.mark.asyncio
async def test_instagram_first_contact_even_if_interest_guessed_this_turn(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "_interes_nuevo": "agency"})
    t = all_text(await d.say("Hola, te vi en Instagram, cómo funciona esto?"))
    assert t[-1].startswith("Qué te interesa más") and servicio.BIENVENIDA not in t
