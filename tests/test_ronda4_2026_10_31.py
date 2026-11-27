"""Переписка владелицы с тестового номера (…8880, 2026-10-30) и ошибки круга 3 живого прогона (2026-10-29):
Instagram вместо фото, повтор одной и той же фразы на «¿qué?», «давайте на звонок» до анкеты, после фото — время, если
звонок уже просил; «Eso te lo platico en la llamada» на вопросы о времени, цена «¿cuánto me costaría?», спасибо за фото
без фото, обещание часа рядом с временем кода. Модель и календарь — заглушки."""
from __future__ import annotations

import pytest

import agente
import interes
import servicio
from tests import agenda_stub
from tests.test_agente_2026_10_26 import dialogo, en_agencia, r, ya_saludo
from tests.test_rag_e2e import all_text

LLAMADA = agente.EN_LLAMADA
DATOS = {"interest": "agency", "is_single": True, "age": 36, "profession": "abogado"}


def _hasta_fotos(d):
    """Её переписка: анкета пройдена, FOTOS спрошен, лид спросил «¿Por qué es necesario?»."""
    en_agencia(d)
    d._add("lead", "Si, hagamos la llamada")
    d._add("anna", "Claro, con gusto.")
    d._add("lead", "si, soy soltero 36, soy abogado")
    d._add("anna", servicio.FOTOS)
    d._add("lead", "¿Por qué es necesario?")
    d._add("anna", "Es solo para saber con quién estoy platicando y tener una idea de ti. No se comparte con nadie más.")


# ── её переписка ──

@pytest.mark.asyncio
async def test_instagram_offer_answered_not_repeated(monkeypatch):
    d, g = dialogo(monkeypatch, DATOS, guion={"Instagram": [r(["Claro, pásamelo 😊"])]})
    _hasta_fotos(d)
    t = all_text(await d.say("¿Puedo enviarte mi Instagram?"))
    assert t == ["Claro, pásamelo 😊"] and servicio.FOTOS not in t


@pytest.mark.asyncio
async def test_instagram_nick_goes_to_human_review(monkeypatch):
    # с 2026-11-27 ник вместо фото засчитывает только человек: бот молчит, Ане ник и кнопки (main)
    d, g = dialogo(monkeypatch, DATOS, guion={"juan": [r(["¡Gracias! 😊"])]})
    _hasta_fotos(d)
    d._add("lead", "¿Puedo enviarte mi Instagram?")
    d._add("anna", "Claro, pásamelo 😊")
    res = await d.say("@juan.abogado36")
    assert all_text(res) == [] and res.get("revision_red_social") == "@juan.abogado36"
    assert not res["extracted"].get("photo_received") and not res.get("aviso_red_social")


@pytest.mark.asyncio
async def test_instagram_approved_then_invitation_without_thanks_for_photos(monkeypatch):
    # Аня нажала «Подходит»: дальше как после фото (её приглашение), но без «gracias por las fotos»
    d, g = dialogo(monkeypatch, {**DATOS, "photo_received": True}, guion={"фото": [r(["¡Gracias! 😊"])]})
    _hasta_fotos(d)
    d._add("lead", "@juan.abogado36")
    t = all_text(await d.say(agente.RED_APROBADA))
    assert not any("por las fotos" in x for x in t) and t[-1] == servicio.INVITACION


def test_social_detector():
    assert agente.red_social("aquí está: instagram.com/juan.perez") == "instagram.com/juan.perez"
    assert agente.red_social("mi correo es juan@ejemplo.com") is None


@pytest.mark.asyncio
async def test_que_after_explanation_not_same_phrase(monkeypatch):
    """«¿Qué?» → бот дважды прислал почти одно и то же («Solo es para uso interno…»)."""
    prev = "Solo es para uso interno, no se comparte con nadie."
    d, g = dialogo(monkeypatch, DATOS, guion={"Qué": [r([prev]), r(["Que si prefieres, me mandas tu Instagram en vez de fotos 😊"])]})
    _hasta_fotos(d)
    d._add("lead", "¿Puedo enviarte mi Instagram?")
    d._add("anna", prev)
    t = all_text(await d.say("¿Qué?"))
    assert prev not in t and t == ["Que si prefieres, me mandas tu Instagram en vez de fotos 😊"]


@pytest.mark.asyncio
async def test_call_before_anketa_no_te_anoto(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"llamada": [r(["Claro, te anoto para la llamada."]), r(["Claro 😊 Antes cuéntame, ¿a qué te dedicas?"])]})
    en_agencia(d)
    d._add("lead", "De qué países son las chicas?")
    d._add("anna", "Son de Rusia, Ucrania y Bielorrusia.")
    t = all_text(await d.say("ok, vamos a la llamada"))
    assert t == ["Claro 😊 Antes cuéntame, ¿a qué te dedicas?"]


@pytest.mark.asyncio
async def test_photo_after_she_asked_call_offers_time(monkeypatch):
    d, g = dialogo(monkeypatch, DATOS, guion={"foto": [r([])]})
    _hasta_fotos(d)
    t = all_text(await d.say("aquí está la foto", photo=True))
    assert t[0] == "¡Gracias por las fotos! 😊" and t[-1].startswith("Estás disponible") and servicio.INVITACION not in t


# ── круг 3 ──

@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["Sí, Anna, me late una llamada. ¿Qué tal mañana en la tarde?",
                               "Ok, ¿cuándo podríamos hacer la llamada?", "Tengo 45 años y dos negocios. ¿Necesitas algún dato más?"])
async def test_no_platico_on_time_questions(monkeypatch, q):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, guion={q[:6]: [r([])]})
    en_agencia(d)
    assert LLAMADA not in all_text(await d.say(q))


@pytest.mark.asyncio
async def test_photo_purpose_answer_passes(monkeypatch):
    ans = "Es para uso interno, para conocer a cada asistente del evento."
    d, g = dialogo(monkeypatch, {"interest": "event", "name": "Luis", "is_single": True}, guion={"foto": [r([ans])]})
    ya_saludo(d)
    d._add("anna", servicio.FOTOS)
    assert ans in all_text(await d.say("La foto para que es ? Disculpa la pregunta?"))


@pytest.mark.asyncio
async def test_costaria_is_price_question(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    en_agencia(d)
    t = all_text(await d.say("¿Cuánto me costaría esa presentación personalizada?"))
    assert t[0] == servicio.PRECIO


@pytest.mark.asyncio
async def test_no_thanks_for_photos_without_photo(monkeypatch):
    d, g = dialogo(monkeypatch, DATOS, guion={"mandé": [r(["¡Gracias por las fotos! 😊"])]})
    _hasta_fotos(d)
    assert not any("fotos" in x.lower() and "gracias" in x.lower() for x in all_text(await d.say("Ya te las mandé, Anna")))


@pytest.mark.asyncio
async def test_no_own_hour_talk_next_to_offer(monkeypatch):
    d, g = dialogo(monkeypatch, {**DATOS, "photo_received": True},
                   guion={"tarde": [r(["La hora exacta te la confirmo en un momento, yo me adapto a tu horario 😊"], acepta_llamada=True)]})
    en_agencia(d, invitado=True)
    t = all_text(await d.say("Sí, claro, dime cuándo te viene bien. Yo estoy disponible en la tarde a partir de las 5 pm"))
    assert t[-1].startswith("Estás disponible") and not any("confirmo" in x for x in t) and LLAMADA not in t


@pytest.mark.asyncio
async def test_no_preference_question_next_to_service_explanation(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"mujeres": [r([LLAMADA], sin_dato=["cuántas mujeres"])]})
    ya_saludo(d)
    t = all_text(await d.say("Quiero algo serio. ¿Cómo funciona la selección? ¿Cuántas mujeres me presentarías?"))
    assert interes.PREGUNTA_PREFERENCIA not in t and servicio.bienvenida_tras_saludo() in t


# ── уточнение владелицы 2026-10-31 ──

@pytest.mark.asyncio
async def test_que_same_meaning_regenerated(monkeypatch):
    """«¿Qué?» → «Solo es para uso interno, así sé con quién platico.» после «Solo es para uso interno, no se comparte con
    nadie.» — похоже по смыслу и словам: переписать, а не слать."""
    prev = "Solo es para uso interno, no se comparte con nadie."
    rep = "Solo es para uso interno, así sé con quién platico."
    nuevo = "Perdón, me expliqué mal 😊 Te preguntaba si puedes mandarme fotos, o si prefieres tu Instagram."
    d, g = dialogo(monkeypatch, DATOS, guion={"Qué": [r([rep]), r([nuevo])]})
    _hasta_fotos(d)
    d._add("lead", "¿Puedo enviarte mi Instagram?")
    d._add("anna", prev)
    t = all_text(await d.say("¿Qué?"))
    assert rep not in t and t == [nuevo] and "aviso_no_entiende" in g.contextos[-1]


def test_meaning_similarity():
    assert agente._parecida("Solo es para uso interno, así sé con quién platico.",
                            "Solo es para uso interno, no se comparte con nadie.")
    assert not agente._parecida("Son de Rusia, Ucrania y Bielorrusia.", "Solo es para uso interno, no se comparte con nadie.")


@pytest.mark.asyncio
async def test_call_before_anketa_bridge_explains_why(monkeypatch):
    """«Si, hagamos la llamada» до анкеты: «Claro, con gusto.» / вопросы — без связки. Модель знает: сказать, зачем."""
    puente = "¡Claro! Para eso platícame un poco de ti, ¿a qué te dedicas?"
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 36}, guion={"hagamos": [r([puente])]})
    en_agencia(d)
    d._add("lead", "De qué países son las chicas?")
    d._add("anna", "Son de Rusia, Ucrania y Bielorrusia.")
    t = all_text(await d.say("Si, hagamos la llamada"))
    assert t == [puente]
    ctx = g.contextos[-1]
    assert "Para eso platícame un poco de ti" in ctx["estado_lead"]["llamada"]
