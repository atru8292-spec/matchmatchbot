"""Агент: 8 правок после прогона на реальных вопросах (решения владелицы 2026-10-26,
docs/real_questions_run_agente_2026-10-26.md). Модель — заглушка, фразы лидов придуманы."""
from __future__ import annotations

import pytest

import agenda
import agente
import ai_conversation as rag
import interes
import servicio
from tests.test_agente_2026_10_26 import AGENTE as AGENTE_T, BY, EVENTO, SALUDO, dialogo, en_agencia, r, ya_saludo
from tests.test_rag_e2e import all_text


def n_bubbles(res):
    return len(all_text(res))


# ───────────────────────── 1. BIENVENIDA и анкета не прилипают ─────────────────────────

@pytest.mark.asyncio
async def test_servicio_label_alone_adds_nothing(monkeypatch):
    """Метка модели «servicio» сама по себе её тексты не добавляет (вопрос не про услугу)."""
    d, g = dialogo(monkeypatch, guion={"Monterrey": [r(["Claro, te podemos ayudar desde allá."], paso="servicio")]})
    ya_saludo(d)
    res = await d.say("vivo en Monterrey, ¿igual se puede?")
    assert servicio.bienvenida_tras_saludo() not in all_text(res) and servicio.ANKETA not in all_text(res)


@pytest.mark.asyncio
async def test_event_lead_never_gets_agency_texts(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"lejos": [r(["Claro, sin presión 🤍"], paso="servicio")]})
    ya_saludo(d)
    res = await d.say("me interesa pero vivo lejos, busco pareja seria")
    assert servicio.bienvenida_tras_saludo() not in all_text(res)


@pytest.mark.asyncio
async def test_not_with_greeting_in_same_turn(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"guapa": [r(["Muy bien, gracias 😊"], paso="servicio")]})
    res = await d.say("Hola guapa, ¿cómo estás? ¿podemos platicar?")
    assert all_text(res)[:3] == SALUDO and n_bubbles(res) <= 4
    assert servicio.bienvenida_tras_saludo() not in all_text(res)


@pytest.mark.asyncio
async def test_busco_pareja_step_once_and_anketa_without_known_data(monkeypatch):
    """Шаг «что за услуга»: её объяснение один раз; анкета без того, что уже известно (холост)."""
    d, g = dialogo(monkeypatch, {"is_single": True}, guion={"busco": [r(["Qué bien."])]})
    ya_saludo(d)
    res = await d.say("soy soltero y busco pareja")
    t = all_text(res)
    assert servicio.bienvenida_tras_saludo() in t and servicio.ANKETA not in t
    assert any("años" in x.lower() or "dedicas" in x.lower() for x in t), "спрашивает только недостающее"
    res2 = await d.say("y busco algo serio, busco pareja")
    assert servicio.bienvenida_tras_saludo() not in all_text(res2)


@pytest.mark.asyncio
async def test_her_manual_bienvenida_counts(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"busco": [r(["Claro 😊"])]})
    d._add("lead", "Hola")
    d._add("anna", servicio.BIENVENIDA, {"manual": True, "source": "echo"})
    res = await d.say("ok, busco pareja")
    assert servicio.bienvenida_tras_saludo() not in all_text(res)


@pytest.mark.asyncio
async def test_model_bubble_equal_to_her_text_not_duplicated(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"linda": [r(["Gracias 😊", servicio.ANKETA, servicio.ANKETA])]})
    ya_saludo(d)
    res = await d.say("qué linda sonrisa")
    assert all_text(res).count(servicio.ANKETA) <= 1


# ───────────────────────── 2. возраст девушек — никогда ─────────────────────────

@pytest.mark.asyncio
async def test_women_age_never_lead_age_limits(monkeypatch):
    """Рамки 28–76 — только для лида: в ответе о возрасте девушек они вырезаются (возраст девушек теперь факт
    своей ветки, 2026-10-27)."""
    q = "¿qué edad tienen las chicas?"
    d, g = dialogo(monkeypatch, guion={"edad": [("buscar", "edad"), r(["Las mujeres tienen entre 28 y 76 años."])]})
    en_agencia(d, invitado=True)
    res = await d.say(q)
    t = " ".join(all_text(res))
    assert "28" not in t and "76" not in t


def test_number_from_fact_of_other_topic_rejected():
    fichas = [BY["policy_age"]["contenido_es"], BY["agency_about"]["contenido_es"]]
    ok, fuera = agente.sin_inventar(["Las mujeres tienen entre 28 y 76 años.", "Ya se formaron alrededor de 180 parejas."],
                                    "", fichas)
    assert ok == ["Ya se formaron alrededor de 180 parejas."] and fuera == ["Las mujeres tienen entre 28 y 76 años."]


# ───────────────────────── 3. цена ивента из настроек ─────────────────────────

@pytest.mark.asyncio
async def test_event_price_kept_when_interest_unknown(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"6000": [r(["El boleto del evento cuesta 6,000 MXN, es una noche para conocer mujeres eslavas."])]})
    ya_saludo(d)
    res = await d.say("$6000 para conocer a alguien?")
    assert any("6,000 MXN" in x for x in all_text(res))


@pytest.mark.asyncio
async def test_event_date_place_link_allowed_in_event_answer(monkeypatch):
    link = "https://www.rusaencdmx.com/18-11-26-slavic-latino-night-halloween"
    d, g = dialogo(monkeypatch, {**EVENTO, "photo_received": True},
                   guion={"cómo compro": [r([f"Es el 18 de noviembre en Polanco. Lo compras aquí: {link}"])]})
    ya_saludo(d)
    res = await d.say("¿cuándo es y cómo compro el boleto?")
    assert any(link in x for x in all_text(res)) and any("18 de noviembre" in x for x in all_text(res))


# ───────────────────────── 4. ручные сообщения Ани считаются ─────────────────────────

@pytest.mark.asyncio
async def test_price_said_by_anna_manually_second_time_silence(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    en_agencia(d)
    d._add("lead", "cuánto cuesta?")
    d._add("anna", "es un servicio 100% personalizado, se depende de tus necesidades", {"manual": True, "source": "echo"})
    res = await d.say("pero en promedio cuánto cuesta el servicio?")
    assert res["action"] == "silent"


def test_dijo_counts_manual_and_ignores_case():
    mem = {"prior": [{"sender": "anna", "direction": "outbound", "text": "TIENES TIEMPO PARA UNA LLAMADA y te platico "
                      "en mas detalles como este funciona?", "meta": {"manual": True, "source": "echo"}}]}
    assert agente._dijo(mem, servicio.INVITACION) and agente.invitacion_reciente(mem)


# ───────────────────────── 5. «cuánto y cómo pago» ─────────────────────────

@pytest.mark.asyncio
async def test_price_and_how_pay_service_her_phrase_and_alert(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    en_agencia(d)
    res = await d.say("cuánto es lo que hay que pagar y cómo pago?")
    assert all_text(res)[0] == servicio.PRECIO and res["action"] == "respond" and res.get("sin_respuesta")


@pytest.mark.asyncio
async def test_price_and_how_pay_event_price_and_page(monkeypatch):
    link = "https://www.rusaencdmx.com/18-11-26-slavic-latino-night-halloween"
    d, g = dialogo(monkeypatch, EVENTO, guion={"cuánto": [r([f"Son 6,000 MXN y se paga en la página del boleto: {link}"])]})
    ya_saludo(d)
    res = await d.say("¿cuánto cuesta y cómo pago el boleto?")
    t = " ".join(all_text(res))
    assert "~9000 MXN~ $6,000 MXN" in " ".join(agente.render(x, AGENTE_T) or x for x in all_text(res)) and link in t


@pytest.mark.asyncio
async def test_price_unclear_clarifying_question(monkeypatch):
    d, g = dialogo(monkeypatch)
    ya_saludo(d)
    res = await d.say("¿cuánto cuesta?")
    assert interes.PREGUNTA_PREFERENCIA in all_text(res) and g.contextos == []


# ───────────────────────── 6. после записи и перенос ─────────────────────────

@pytest.mark.asyncio
async def test_no_name_email_again_and_no_avisame(monkeypatch):
    d, g = dialogo(monkeypatch, {"name": "Iván Pérez", "email": "ivan@ejemplo.com"},
                   guion={"👍": [r(["Perfecto, ¿me pasas tu nombre completo y tu email?",
                                    "Cuando tengas el día y la hora me avisas y agendamos la llamada."])]})
    en_agencia(d, invitado=True)
    res = await d.say("👍")
    t = " ".join(all_text(res))
    assert "nombre completo" not in t and "me avisas" not in t and res.get("agenda")


@pytest.mark.parametrize("texto", ["no puedo ese día", "¿podemos cambiar la llamada a otro día?"])
@pytest.mark.asyncio
async def test_reschedule_next_free_slot_from_nine(monkeypatch, texto):
    d, g = dialogo(monkeypatch)
    en_agencia(d, invitado=True)
    res = await d.say(texto)
    assert res.get("agenda") and int(res["agenda"]["when"][11:13]) >= 9
    assert not any("qué día" in x.lower() for x in all_text(res))


@pytest.mark.asyncio
async def test_reschedule_event_call_next_slot(monkeypatch):
    """Перенос звонка перед ивентом — следующий слот в окнах Риты (решение 2026-10-27, было: тишина)."""
    d, g = dialogo(monkeypatch, EVENTO)
    ya_saludo(d)
    d._add("anna", "estas disponible para una breve video llamada jueves a las 1pm?", {"manual": True, "source": "echo"})
    res = await d.say("tenemos que reprogramar la llamada por favor")
    assert res["action"] == "respond" and res.get("agenda") and "breve video llamada" in all_text(res)[-1]


# ───────────────────────── 7. деловое предложение ─────────────────────────

@pytest.mark.parametrize("texto", ["Hola, te ofrezco mis servicios de marketing para tu agencia",
                                   "¿les interesa una colaboración con mi empresa?",
                                   "me gustaría organizar algo similar en otro país contigo"])
@pytest.mark.asyncio
async def test_business_proposal_silent_and_alert(monkeypatch, texto):
    d, g = dialogo(monkeypatch)
    ya_saludo(d)
    res = await d.say(texto)
    assert res["action"] == "silent" and "Деловое предложение" in res["silent_reason"] and g.contextos == []
    assert "Деловое предложение" in rag.silent_alert(res["silent_reason"])


@pytest.mark.asyncio
async def test_profession_publicista_not_business(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"publicista": [r(["Gracias."])]})
    en_agencia(d)
    res = await d.say("soltero, 40, soy publicista")
    assert res["action"] == "respond"


# ───────────────────────── 8. ивент: анкета → фото → ссылка ─────────────────────────

@pytest.mark.asyncio
async def test_event_after_anketa_asks_photo_no_link(monkeypatch):
    link = "https://www.rusaencdmx.com/18-11-26-slavic-latino-night-halloween"
    d, g = dialogo(monkeypatch, {"interest": "event"},
                   guion={"Iván": [r([f"¡Gracias, Iván! Aquí compras tu boleto: {link}"],
                                     extracted={"name": "Iván", "is_single": True, "age": 41})]})
    ya_saludo(d)
    res = await d.say("Me llamo Iván, soltero, 41, ingeniero")
    t = " ".join(all_text(res))
    assert servicio.FOTOS in all_text(res) and link not in t and "2 o 3" not in t


@pytest.mark.asyncio
async def test_event_after_photo_call_not_link(monkeypatch):
    """После фото — её приглашение на звонок и время, ссылка только по просьбе или после отказа (2026-10-27)."""
    link = "https://www.rusaencdmx.com/18-11-26-slavic-latino-night-halloween"
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 41, "profession": "ingeniero"},
                   guion={"": [r([f"¡Gracias por las fotos! Aquí apartas tu lugar: {link}"])]})
    ya_saludo(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("", photo=True)
    t = all_text(res)
    assert not any(link in x for x in t) and agenda.INVITA_EVENTO in t


# ───────────────────────── регрессия перепрогона 2026-10-26 ─────────────────────────

@pytest.mark.parametrize("q,b", [("¿cuántas fotos?", "2 o 3 fotos está perfecto."),
                                 ("vivo lejos, ¿se puede?", "Claro, te podemos ayudar con matchmaking personalizado.")])
@pytest.mark.asyncio
async def test_answer_using_her_phrase_not_cut(monkeypatch, q, b):
    d, g = dialogo(monkeypatch, guion={q: [r([b])]})
    en_agencia(d, invitado=True)
    res = await d.say(q)
    assert all_text(res) == [b]


@pytest.mark.asyncio
async def test_number_from_base_fact_without_search_kept(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"dura": [r(["La llamada dura 30 minutos y es gratis."])]})
    en_agencia(d, invitado=True)
    res = await d.say("¿cuánto dura la llamada?")
    assert all_text(res)[0] == "Dura unos 30 minutos 😊"      # теперь кодом из факта (третий прогон)


@pytest.mark.asyncio
async def test_own_words_invitation_replaced_by_hers(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "contador",
                                 "photo_received": True},
                   guion={"ok": [r(["Gracias 😊", "Te platico en la llamada cómo funciona todo, ¿te parece bien?"])]})
    en_agencia(d)
    d._add("lead", "Soltero, 40, contador")
    d._add("anna", servicio.FOTOS)
    d._add("lead", "[photo received]", {"content_type": "photo"})
    d._add("anna", "¡Gracias por las fotos! 😊")
    res = await d.say("ok, gracias por la info")
    t = all_text(res)
    assert servicio.INVITACION in t and not any("te parece bien" in x for x in t)


@pytest.mark.asyncio
async def test_own_words_invitation_before_anketa_not_sent(monkeypatch):
    """Приглашение на звонок — только после анкеты и фото (2026-10-29): до них своё приглашение модели не идёт и её
    INVITACION вместо него тоже."""
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"ok": [r(["Gracias 😊", "Te platico en la llamada cómo funciona todo, ¿te parece bien?"])]})
    en_agencia(d)
    res = await d.say("ok, gracias por la info")
    t = all_text(res)
    assert servicio.INVITACION not in t and not any("llamada" in x for x in t)
