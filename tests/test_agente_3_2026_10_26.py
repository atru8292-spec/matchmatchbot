"""Агент: третий прогон на реальных вопросах (решения владелицы 2026-10-26, пункты 1–13).
Модель — заглушка, фразы лидов придуманы."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import agenda
import agente
import ai_conversation as rag
import booking
import db
import escalation
import filters
import sender
import servicio
from tests.test_agente_2026_10_26 import AGENTE, BY, EVENTO, SALUDO, dialogo, en_agencia, r, ya_saludo
from tests.test_rag_e2e import all_text


def unido(res) -> str:
    return " ".join(all_text(res))


# ───────────────────────── 1. метки [..] не уходят никогда ─────────────────────────

def _send_stubs(monkeypatch, rendered):
    enviados = []

    async def send_one(chat_id, text):
        enviados.append(text)
        return True
    monkeypatch.setattr(sender, "render_bubbles", AsyncMock(return_value=rendered))
    monkeypatch.setattr(sender, "send_one", send_one)
    monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(db, "save_outbound", AsyncMock())
    alerta = AsyncMock()
    monkeypatch.setattr(escalation, "notify_placeholder", alerta)
    monkeypatch.setattr(escalation, "notify_error", AsyncMock())
    return enviados, alerta


@pytest.mark.asyncio
async def test_placeholder_sentence_dropped_and_alert(monkeypatch):
    enviados, alerta = _send_stubs(monkeypatch, ["El [event_date] hay noche de solteros. ¿Vienes? 🤍", "Te espero"])
    await sender.send("wa_5215500000001", ["x"])
    assert enviados == ["¿Vienes? 🤍", "Te espero"] and not any("[" in t for t in enviados)
    alerta.assert_awaited_once()


@pytest.mark.asyncio
async def test_only_placeholders_safe_text(monkeypatch):
    enviados, alerta = _send_stubs(monkeypatch, ["[event_address]"])
    await sender.send("wa_5215500000002", ["x"])
    assert enviados == [sender.SAFE_TEXT]
    alerta.assert_awaited_once()


def test_greeting_event_renders_without_placeholders():
    txt = agente.render(BY["greeting_event"]["contenido_es"], AGENTE)
    assert txt and "[" not in txt


# ───────────────────────── 2. длительность звонка ─────────────────────────

@pytest.mark.asyncio
async def test_event_call_duration_15_no_time_proposal(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"cuánto": [r(["Son 20 minutos."])]})
    ya_saludo(d)
    res = await d.say("oye y cuánto tiempo dura la videollamada?")
    t = all_text(res)
    assert t[0] == "Dura unos 15 minutos 😊" and "20" not in unido(res) and not res.get("agenda")


@pytest.mark.asyncio
async def test_agency_call_duration_30_then_slot(monkeypatch):
    d, g = dialogo(monkeypatch)
    en_agencia(d, invitado=True)
    res = await d.say("va, ¿cuánto tiempo toma la llamada?")
    t = all_text(res)
    assert t[0] == "Dura unos 30 minutos 😊" and any("disponible" in x.lower() for x in t[1:])


@pytest.mark.asyncio
async def test_call_duration_without_fact_honest_and_alert(monkeypatch):
    monkeypatch.setattr(agente, "duracion_texto", lambda by_id, settings, ruta: None)
    d, g = dialogo(monkeypatch, EVENTO)
    ya_saludo(d)
    res = await d.say("¿cuánto dura la llamada?")
    assert all_text(res)[0] == agente.SIN_HORARIO and res.get("sin_respuesta")


def test_duration_question_detection():
    mem = {"prior": []}
    assert agente.pregunta_duracion("¿Cuánto tiempo dura la videollamada?", mem)
    assert agente.pregunta_duracion("cuantos minutos es la llamada", mem)
    assert agente.pregunta_duracion("¿Cuánto tiempo necesitas para la video llamada de mañana?", mem)
    assert not agente.pregunta_duracion("¿cuánto dura el evento?", mem)


# ───────────────────────── 3. фото лида в агентстве ─────────────────────────

@pytest.mark.asyncio
async def test_agency_photo_thanks_and_invitation(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 44, "profession": "arquitecto"},
                   guion={"foto": [r(["¡Qué buena foto! Te platico cómo funciona y qué sigue."])]})
    en_agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("", photo=True)
    assert all_text(res) == [agente.GRACIAS_FOTOS, servicio.INVITACION]


@pytest.mark.asyncio
async def test_agency_photo_with_incomplete_data_still_invitation(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"foto": [r(["Gracias. Te cuento los detalles después."])]})
    en_agencia(d)
    res = await d.say("ahí te va una", photo=True)
    assert all_text(res) == [agente.GRACIAS_FOTOS, servicio.INVITACION]


def test_empty_promises_removed():
    out = agente.limpiar_frases(["Claro que sí. Te platico cómo funciona y qué sigue.", "Te cuento los detalles."], "ok")
    assert out == ["Claro que sí."]


# ───────────────────────── 4. «gracias por los datos» ─────────────────────────

def test_thanks_for_data_replaced():
    out = agente.limpiar_frases(["Gracias por la información. Qué bien que vivas cerca."], "vivo en Coyoacán")
    assert out == ["¡Gracias! 😊 Qué bien que vivas cerca."]
    assert agente.limpiar_frases(["Muchas gracias por tus datos."], "x") == ["¡Gracias! 😊"]


# ───────────────────────── 5. зачем фото — обе ветки одинаково ─────────────────────────

@pytest.mark.parametrize("lead", [None, EVENTO])
@pytest.mark.asyncio
async def test_photo_purpose_same_in_both_branches(monkeypatch, lead):
    d, g = dialogo(monkeypatch, lead, guion={"para": [r(["Es para que podamos invitar mujeres para ti."])]})
    en_agencia(d) if lead is None else ya_saludo(d)
    res = await d.say("¿y la foto para qué la quieres?")
    assert all_text(res)[0] == agente.PARA_QUE_FOTO
    assert "invitar mujeres" not in unido(res)


# ───────────────────────── 6. следующий шаг после ответа ─────────────────────────

@pytest.mark.asyncio
async def test_single_far_away_gets_missing_anketa(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"Monterrey": [r(["En Monterrey también te podemos ayudar."])]})
    en_agencia(d)
    res = await d.say("Soltero\nPero vivo en Monterrey")
    t = all_text(res)
    assert t[-1] == servicio.P_EDAD_PROFESION and servicio.ANKETA not in t


@pytest.mark.asyncio
async def test_complete_data_gets_photo_step(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"dentista": [r(["Qué padre."])]})
    en_agencia(d)
    res = await d.say("soy divorciado, tengo 52 y soy dentista")
    assert all_text(res)[-1] == servicio.FOTOS


def test_next_step_helper_order():
    mem = {"prior": []}
    assert agente.siguiente_suyo({}, mem, "busco pareja", "servicio", False) == [servicio.ANKETA]
    completo = {"is_single": True, "age": 40, "profession": "abogado"}
    assert agente.siguiente_suyo(completo, mem, "x", "servicio", False) == [servicio.FOTOS]
    assert agente.siguiente_suyo({**completo, "photo_received": True}, mem, "x", "servicio", False) == [servicio.INVITACION]


# ───────────────────────── 7. анкета первым сообщением ─────────────────────────

@pytest.mark.parametrize("texto", ["Soy divorciado, tengo 48 años, tengo 3 negosios",
                                   "Hola, soy divorciado, tengo 50 años y tengo mi negocio"])
@pytest.mark.asyncio
async def test_first_message_with_data_greeting_and_photo_step(monkeypatch, texto):
    d, g = dialogo(monkeypatch)
    res = await d.say(texto)
    t = all_text(res)
    assert servicio.ANKETA not in t and t[-1] == servicio.FOTOS and t[:len(t) - 1] == SALUDO
    assert d.lead.get("age") in (48, 50) and d.lead.get("is_single") is True
    assert not d.model_calls and not g.contextos, "модель не нужна"


@pytest.mark.asyncio
async def test_first_message_partial_data_asks_only_missing(monkeypatch):
    d, g = dialogo(monkeypatch)
    res = await d.say("Soy soltero y tengo 41 años")
    assert all_text(res)[-1] == "Platicame de ti - a que te dedicas?"


# ───────────────────────── 8. любой не испанский язык ─────────────────────────

@pytest.mark.parametrize("texto,idioma", [("Hallo, wie geht es dir?", "немецкий"),
                                          ("Bonjour, je voudrais des informations", "французский"),
                                          ("Olá, tudo bem? Eu gostaria de saber mais", "португальский")])
def test_other_languages_silent(texto, idioma):
    assert filters.idioma_extranjero(texto) == idioma
    dec = filters.decide({"phone": "wa_1", "mode": "auto"}, False, texto)
    assert dec.action == "silent_language" and dec.alert_manager


@pytest.mark.parametrize("texto", ["Hola, ¿cómo estás?", "Hola soy Hans de Alemania", "Olá"])
def test_spanish_not_foreign(texto):
    assert filters.idioma_extranjero(texto) is None


# ───────────────────────── 9. «¡Perfecto!» не уходит ─────────────────────────

def test_booking_confirmation_listo():
    from datetime import datetime
    res = booking.Result(outcome=booking.Outcome.BOOKED, when=datetime(2026, 11, 3, 10, 0))
    msg = booking.message_for(res)
    assert msg.startswith("¡Listo! Te confirmo la videollamada") and "Perfecto" not in msg


def test_model_perfecto_dropped():
    assert agente.limpiar_frases(["¡Perfecto! Nos vemos ahí."], "ok") == ["Nos vemos ahí."]
    assert agente.limpiar_frases(["¡Perfecto!"], "ok") == []           # «¡Listo!» — только в booking (2026-10-27)


# ───────────────────────── 10. низкооплачиваемая профессия ─────────────────────────

@pytest.mark.parametrize("texto,prof", [("Soy chofer de uber", "chofer"), ("trabajo de mesero en un restaurante", "mesero"),
                                        ("soy estudiante de ingeniería", "estudiante"),
                                        ("soy conductor de camión", "conductor"), ("trabajo como guardia de seguridad", "guardia de seguridad"),
                                        ("soy repartidor de rappi", "repartidor"), ("soy albañil", "albañil")])
def test_low_income_detected(texto, prof):
    assert agente.bajo_ingreso(None, texto) == prof


@pytest.mark.parametrize("texto", ["soy ingeniero", "soy contador", "soy empleado de oficina", "trabajo en sistemas",
                                   "tengo mi negocio", "busco una mesera bonita", "soy conductor de televisión",
                                   "soy vendedor de bienes raíces"])
def test_middle_or_unclear_professions_continue(texto):
    assert agente.bajo_ingreso(None, texto) is None


@pytest.mark.parametrize("lead", [None, EVENTO])
@pytest.mark.asyncio
async def test_low_income_silent_both_branches(monkeypatch, lead):
    d, g = dialogo(monkeypatch, lead, guion={"chofer": [r(["Qué bien."])]})
    en_agencia(d) if lead is None else ya_saludo(d)
    res = await d.say("Tengo 39 años, soy chofer")
    assert res["action"] == "silent" and res["bajo_ingreso"] == "chofer" and not all_text(res)


@pytest.mark.asyncio
async def test_low_income_from_model_extracted(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"camión": [r(["Gracias."], extracted={"profession": "taxista"})]})
    en_agencia(d)
    res = await d.say("manejo un camión de carga, 48 años")
    assert res["action"] == "silent" and res["bajo_ingreso"]


@pytest.mark.asyncio
async def test_low_income_alert_text_and_button(monkeypatch):
    sent = AsyncMock()
    monkeypatch.setattr(escalation, "_send_business_alert", sent)
    await escalation.notify_low_income({"phone": "wa_5215500000003", "name": "X"}, "soy mesero", "mesero")
    args, kwargs = sent.call_args
    texto = " ".join(str(a) for a in args)
    assert "Бот отключился: у лида низкооплачиваемая профессия (mesero), скорее всего не потянет. Посмотри сама" in texto
    assert "Карточка" in str(args) + str(kwargs) and kwargs.get("also_dev") is True


# ───────────────────────── 11. первый вопрос о цене услуги ─────────────────────────

@pytest.mark.asyncio
async def test_first_price_phrase_and_owner_invitation_then_yes_slot(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    en_agencia(d)
    res = await d.say("¿y cuánto cuesta el servicio?")
    assert all_text(res) == [servicio.PRECIO, agente.INVITA_PRECIO]
    g.guion["sí, va"] = [r(["Claro, con gusto 😊", "Antes cuéntame, ¿cuántos años tienes y a qué te dedicas?"])]
    res2 = await d.say("sí, va")
    # анкеты ещё нет — время после квалификации (2026-10-28); анкету уже задавали — модель своими словами (2026-10-29)
    assert all_text(res2) == ["Claro, con gusto 😊", "Antes cuéntame, ¿cuántos años tienes y a qué te dedicas?"]
    assert g.contextos[-1]["aviso"].startswith("Quiere la llamada, pero todavía falta")


@pytest.mark.asyncio
async def test_price_after_agreeing_to_invitation_gets_slot(monkeypatch):
    d, g = dialogo(monkeypatch)
    en_agencia(d, invitado=True)
    res = await d.say("si\ncuanto cuesta?")
    t = all_text(res)
    assert t[0] == servicio.PRECIO and agente.INVITA_PRECIO not in t and any("disponible" in x.lower() for x in t)


@pytest.mark.asyncio
async def test_price_when_invited_but_not_answered_only_phrase(monkeypatch):
    d, g = dialogo(monkeypatch)
    en_agencia(d, invitado=True)
    res = await d.say("¿cuánto cuesta el servicio?")
    assert all_text(res) == [servicio.PRECIO]


@pytest.mark.asyncio
async def test_event_price_not_owner_invitation(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"boleto": [r(["El boleto cuesta 6,000 MXN."])]})
    ya_saludo(d)
    res = await d.say("¿cuánto cuesta el boleto del evento?")
    assert agente.INVITA_PRECIO not in all_text(res) and servicio.PRECIO not in all_text(res)


# ───────────────────────── 12. не может на ивент ─────────────────────────

@pytest.mark.asyncio
async def test_cant_attend_event_owner_text_without_known_parts(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO)
    ya_saludo(d)
    res = await d.say("esa fecha no puedo ir 😕 ¿cada cuánto hacen eventos?")
    esperado = (agente.NO_PUEDE_EVENTO + " " + agente.NO_PUEDE_EVENTO_DATOS + "tu edad? a que te dedicas?")
    assert all_text(res) == [esperado]
    assert (res.get("rag_estado") or {}).get("espera_siguiente_evento") is True


@pytest.mark.asyncio
async def test_cant_attend_all_known_only_first_part(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 38, "profession": "médico"})
    ya_saludo(d)
    res = await d.say("no voy a poder ir al evento")
    assert all_text(res) == [agente.NO_PUEDE_EVENTO]


def test_cant_attend_full_text_verbatim_when_nothing_known():
    t = agente.no_puede_evento_textos({}, {"prior": []})[0]
    assert t == ("No pasa nada, hacemos eventos más o menos cada mes, así que vas a tener otra oportunidad 😊 Para "
                 "avisarte en cuanto tenga la fecha del siguiente, platicame de ti - como te llamas, eres soltero? "
                 "tu edad? a que te dedicas?")


# ───────────────────────── 13. guapa, флирт, автоприветствие ─────────────────────────

@pytest.mark.asyncio
async def test_guapa_first_message_greeting_and_short_answer(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"guapa": [r(["¡Gracias, qué lindo! Muy bien. Claro, te platico cómo funciona todo."])]})
    res = await d.say("Hola guapa, ¿qué tal? ¿Platicamos un rato?")
    t = all_text(res)
    assert t[:len(SALUDO)] == SALUDO and len(t) <= len(SALUDO) + 1
    assert "lindo" not in unido(res).lower() and "te platico cómo funciona" not in unido(res).lower()


@pytest.mark.asyncio
async def test_flirt_not_followed(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"hermosa": [r(["Ay, me halagas 😊 Cuéntame, ¿qué buscas?"])]})
    en_agencia(d)
    res = await d.say("eres muy hermosa")
    assert "halagas" not in unido(res)


@pytest.mark.asyncio
async def test_hola_after_auto_greeting_gets_her_greeting(monkeypatch):
    """Автоответ не считается ответом бота (решение владелицы 2026-10-27): на «Hola» — её приветствие."""
    d, g = dialogo(monkeypatch, guion={"Hola": [r(["Hola 😊"])]})
    d._add("anna", "¡Hola! Gracias por escribir a Match Match.", {"source": "auto_greeting"})
    res = await d.say("Hola")
    assert all_text(res) == SALUDO and not g.contextos


# ───────────────────────── по живому прогону 2026-10-26 (раунд 1) ─────────────────────────

def test_event_price_with_dollar_sign_kept():
    ajustes = {**AGENTE, "event_price_nonmember": "6000"}
    ok, fuera = agente.sin_suma(["El boleto cuesta $6,000 MXN."], ajustes, "evento")
    assert ok == ["El boleto cuesta $6,000 MXN."] and not fuera
    assert agente.sin_suma(["Son $10,000 USD."], ajustes, "evento")[1]


@pytest.mark.asyncio
async def test_not_in_mexico_on_event_date_owner_text(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO)
    ya_saludo(d)
    res = await d.say("¿Cada cuándo hacen eventos? El 18 no estaré en México")
    assert all_text(res)[0].startswith(agente.NO_PUEDE_EVENTO)


@pytest.mark.parametrize("burbuja", ["Claro, no hay prisa. Solo me falta tu edad.",
                                     "Claro, no hay prisa. Yo te ayudo con todo el proceso."])
def test_empty_phrases_dropped(burbuja):
    assert agente.limpiar_frases([burbuja], "ok") == ["Claro, no hay prisa."]


@pytest.mark.asyncio
async def test_model_own_anketa_replaced_by_hers(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"cuenta": [r(["Aquí hacemos todo por chat.",
                                                     "Platícame, ¿eres soltero, cuántos años tienes y a qué te dedicas?"])]})
    ya_saludo(d)
    d._add("lead", "busco pareja")
    d._add("anna", servicio.bienvenida_tras_saludo())
    res = await d.say("no quiero crear cuenta, ¿hay otra forma?")
    t = all_text(res)
    assert t == ["Aquí hacemos todo por chat.", servicio.ANKETA]


@pytest.mark.asyncio
async def test_women_age_agency_fact_kept(monkeypatch):
    """Возраст девушек в агентстве (2026-10-27): факт своими словами, без алерта про возраст."""
    d, g = dialogo(monkeypatch, guion={"edad": [("buscar", "edad de las mujeres"),
                                                r(["La búsqueda es a tu medida, según la edad que buscas. Hay unas 6,000 "
                                                   "mujeres en la base y, si hace falta, buscamos fuera."])]})
    en_agencia(d, invitado=True)
    res = await d.say("¿qué edad tienen las chicas?")
    assert "6,000" in " ".join(all_text(res)) and not res.get("sin_respuesta")


@pytest.mark.asyncio
async def test_event_call_duration_then_name_email(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO)
    ya_saludo(d)
    res = await d.say("Sí, me parece bien que agendemos. ¿Cuánto tiempo ocupas para la videollamada?")
    assert all_text(res) == ["Dura unos 15 minutos 😊", servicio.NOMBRE_EMAIL]


@pytest.mark.asyncio
async def test_photo_not_asked_again_after_ok(monkeypatch):
    d, g = dialogo(monkeypatch, {"is_single": True, "age": 45, "profession": "empresario"},
                   guion={"Ok": [r(["Cuando puedas mándame unas fotos tuyas por aquí."])]})
    en_agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("Ok")
    assert not all_text(res)


@pytest.mark.asyncio
async def test_undecided_lead_after_greeting_gets_her_preference_question(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"guapa": [r(["Ay, me halagas."])]})
    ya_saludo(d)
    res = await d.say("oye guapa, ¿Platicamos un rato?")
    t = all_text(res)
    assert t[0] == "Jaja gracias 😊" and "Claro 😊" in t and t[-1] == rag.interes.PREGUNTA_PREFERENCIA


# ───────────────────────── по живому прогону 2026-10-26 (раунд 2, только заглушки) ─────────────────────────

@pytest.mark.parametrize("texto", ["Déjame acomodarme en el trabajo y mañana te confirmo", "Lo considero y luego te digo"])
@pytest.mark.asyncio
async def test_postponing_gets_no_next_step(monkeypatch, texto):
    d, g = dialogo(monkeypatch, guion={texto.split()[0]: [r(["Claro, no hay prisa."])]})
    ya_saludo(d)
    res = await d.say(texto)
    assert all_text(res) == ["Claro, no hay prisa."]


@pytest.mark.asyncio
async def test_event_photo_request_after_model_me_faltan(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "event"},
                   guion={"finanzas": [r(["¡Gracias! 😊", "Solo me faltan unas fotos tuyas para mandarte el link."],
                                         extracted={"name": "Raúl", "is_single": True, "profession": "finanzas", "age": 39})]})
    ya_saludo(d)
    res = await d.say("Soy soltero, me llamo Raúl, trabajo en finanzas, 39 años")
    t = all_text(res)
    assert not any("faltan" in x for x in t) and servicio.FOTOS in t


@pytest.mark.asyncio
async def test_bare_thanks_to_compliment_dropped(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"bonita": [r(["Gracias."])]})
    ya_saludo(d)
    d._add("lead", "busco pareja")
    d._add("anna", servicio.bienvenida_tras_saludo())
    res = await d.say("Q bonita sonrisa")
    assert "Gracias." not in all_text(res)


@pytest.mark.asyncio
async def test_avisame_not_about_call_dropped(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"acomodarme": [r(["Claro, no hay prisa. Avísame cuando estés listo y lo retomamos."])]})
    ya_saludo(d)
    res = await d.say("Dame chance de acomodarme en Querétaro")
    assert all_text(res) == ["Claro, no hay prisa."]


# ───────────────────────── по ревью ─────────────────────────

@pytest.mark.parametrize("texto", ["Soy empresario, mi chofer me lleva", "soy médico, hoy estoy de guardia",
                                   "soy dueño de un negocio de delivery", "soy ingeniero, mi hijo es estudiante",
                                   "reparto utilidades con mis socios"])
def test_low_income_not_from_other_words(texto):
    assert agente.bajo_ingreso(None, texto) is None


def test_duration_not_other_questions():
    mem = {"prior": [{"sender": "anna", "direction": "outbound", "text": servicio.INVITACION, "meta": {}}]}
    assert not agente.pregunta_duracion("¿cuánto tarda en encontrarme pareja?", mem)
    assert not agente.pregunta_duracion("¿cuánto dura el evento?", mem)
    assert agente.pregunta_duracion("¿y cuánto dura?", mem)


def test_cant_attend_not_call_reschedule():
    mem = {"prior": [], "ultimo_mensaje_anna": "Estás disponible lunes 26 de octubre a las 11:00 AM?"}
    assert not agente.no_puede_evento("ese día no puedo", mem, "evento")
    assert not agente.no_puede_evento("no estoy en México, ¿se puede?", {"prior": []}, "servicio")


def test_risk_words_narrow():
    assert not agente.riesgo_datos("busco pareja, tengo 40 años")
    assert agente.riesgo_datos("soy casado, tengo 40 años")


def test_describing_wanted_woman_not_flirt():
    assert agente.limpiar_frases(["Gracias. Qué bonito lo que buscas."], "busco una mujer bonita") == \
        ["Gracias. Qué bonito lo que buscas."]


def test_perfecto_with_emoji_only():
    assert agente.limpiar_frases(["¡Perfecto! 🙌"], "ok") == []
