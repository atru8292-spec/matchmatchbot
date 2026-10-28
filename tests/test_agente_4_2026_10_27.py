"""Агент, решения владелицы 2026-10-27: тема маскарад, автоответ, мелочи третьего прогона, возраст девушек,
звонок перед ивентом (15 минут, Рита, «Ивент» в календаре). Модель и календарь — заглушки (события не создаются).
Фразы лидов — настоящие из выгрузки (разрешение владелицы), телефоны и почты заменены."""
from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

import agenda
import agente
import ai_conversation as rag
import booking
import db
import escalation
import interes
import knowledge
import sender
import servicio
from tests.test_agente_2026_10_26 import AGENTE, BY, EVENTO, SALUDO, dialogo, en_agencia, r, ya_saludo
from tests import agenda_stub
from tests.test_rag_e2e import all_text

TEMA = "Esta vez es una noche de máscaras 🎭"
# настоящий автоответ WhatsApp (начало и конец), его вопрос — «¿Te gustaría participar?»
AUTO_EVENTO = ("👉 ¡Bienvenido a Match Match Agency! ✨\n\nEstamos organizando un evento exclusivo para solteros:\n\n"
               "🌟 SLAVIC LATINO CONNECT NIGHT \n🗓️ Miercoles 18 de Noviembre 2026\n\n👉 ¿Te gustaría participar?")
AUTO_SOLTERO = "¡Hola! Gracias por escribir a Match Match. ¿Eres soltero y estás buscando una relación seria?"


def unido(res) -> str:
    return " ".join(all_text(res))


# ───────────────────────── 1. тема ивента: маскарад ─────────────────────────

def test_greeting_hola_theme_mascarada():
    t = " ".join(SALUDO)
    assert TEMA in t and "Halloween" not in t and "🎃" not in t


def test_greeting_hola_theme_from_settings():
    otra = {**AGENTE, "event_theme_phrase": "Esta vez la noche es de gala ✨"}
    t = " ".join(rag.greeting_hola_bubbles(BY["greeting_hola"], otra))
    assert "de gala" in t and "máscaras" not in t


def test_greeting_event_and_fact_mascarada():
    assert TEMA in agente.render(BY["greeting_event"]["contenido_es"], AGENTE)
    assert BY["event_halloween"]["contenido_es"] == TEMA
    assert "Halloween" not in rag.HALLOWEEN_PHRASE


# ───────────────────────── 2. автоответ WhatsApp не считается ответом бота ─────────────────────────

@pytest.mark.asyncio
async def test_hola_after_auto_reply_greeting_hola(monkeypatch):
    """A20: «Hola» после автоответа — её greeting_hola, как первый контакт."""
    d, g = dialogo(monkeypatch)
    d._add("lead", "Hola")
    d._add("anna", AUTO_EVENTO, {"source": "auto_greeting"})
    res = await d.say("Hola")
    assert all_text(res) == SALUDO


@pytest.mark.asyncio
async def test_answer_to_auto_question_next_step_without_greeting(monkeypatch):
    """Лид сразу ответил на вопрос автоответа («sí») — без приветствия, следующий шаг (её вопросы анкеты)."""
    d, g = dialogo(monkeypatch, guion={"Sí": [r(["Qué bien."])]})
    d._add("anna", AUTO_SOLTERO, {"source": "auto_greeting"})
    res = await d.say("Sí")
    t = all_text(res)
    assert SALUDO[0] not in t and t[-1] == servicio.P_EDAD_PROFESION and d.lead.get("is_single") is True


@pytest.mark.asyncio
async def test_question_after_auto_reply_greeting_and_answer(monkeypatch):
    """B06 после автоответа: её приветствие и короткий живой ответ с «Claro»."""
    d, g = dialogo(monkeypatch, guion={"guapa": [r(["Muy bien, gracias 😊"])]})
    d._add("anna", AUTO_EVENTO, {"source": "auto_greeting"})
    res = await d.say("Hola guapa, ¿cómo estás? ¿Podemos hablar?")
    t = all_text(res)
    assert t[:2] == SALUDO[:2] and "Claro" in t[-1] and "guap" not in unido(res).lower().replace("hola guapa", "")


# ───────────────────────── 2. мелочи третьего прогона ─────────────────────────

def test_listo_only_in_booking():
    assert agente.limpiar_frases(["¡Listo! Te espero entonces."], "ok") == ["Te espero entonces."]
    assert agente.limpiar_frases(["¡Listo!"], "ok") == []
    res = booking.Result(outcome=booking.Outcome.BOOKED, when=datetime(2026, 11, 3, 10, 0, tzinfo=booking.CDMX))
    assert booking.message_for(res).startswith("¡Listo! Te confirmo la videollamada")


@pytest.mark.parametrize("texto", ["Dame oportunidad de asentarme en puebla y te confirmo mañana \nEste espacio por favor\nGracias",
                                   "Considero la oferta y te confirmaré ya que trabajo y vivo en Tijuana BC y debo coordinar "
                                   "mis tiempos de trabajo y traslado,pero muy interesado"])
@pytest.mark.asyncio
async def test_postponing_warm_short(monkeypatch, texto):
    """A17, B04: лид откладывает — тепло и коротко, без анкеты и без «¿qué te interesa más?»."""
    d, g = dialogo(monkeypatch, guion={texto.split()[0]: [r(["Claro, sin prisa 😊", "¿Qué te interesa más, el evento o la búsqueda?"],
                                                           paso="anketa")]})
    ya_saludo(d)
    res = await d.say(texto)
    assert all_text(res) == ["Claro, sin prisa 😊"]


@pytest.mark.asyncio
async def test_compliment_to_anna_jaja_gracias(monkeypatch):
    """S3, ход 2: «😍 / Q linda mirada…» — «Jaja gracias 😊», без флирта; дальше её анкета."""
    d, g = dialogo(monkeypatch, guion={"linda": [r(["Gracias.", "Me halagas mucho."])]})
    ya_saludo(d)
    d._add("lead", "busco pareja")
    d._add("anna", servicio.bienvenida_tras_saludo())
    res = await d.say("😍\nQ linda mirada\nDe esas q te paralizan el corazon")
    t = all_text(res)
    assert t[0] == agente.GRACIAS_PIROPO and "halagas" not in unido(res) and t[-1] == servicio.ANKETA


@pytest.mark.asyncio
async def test_event_price_answer_without_service_price_phrase(monkeypatch):
    """B02: в ответ про цену ивента не вставлять её фразу о цене услуги."""
    d, g = dialogo(monkeypatch, guion={"6000": [r(["El evento es para conocer a varias mujeres eslavas que viven en CDMX. "
                                                   "Si te refieres al servicio personalizado, es un servicio 100% "
                                                   "personalizado, se depende de tus necesidades."])]})
    ya_saludo(d)
    res = await d.say("$6000 para conocer una chica de afuera")
    assert "100%" not in unido(res) and "varias mujeres" in unido(res)


@pytest.mark.asyncio
async def test_long_photo_request_replaced_by_hers(monkeypatch):
    """S2, ход 3: многословная просьба о фото — её FOTOS."""
    d, g = dialogo(monkeypatch, {"interest": "event"},
                   guion={"sistemas": [r(["¡Gracias! 😊", "Solo me faltan unas fotos tuyas para poder avisarte del "
                                                         "siguiente evento y mandarte el link cuando salga."],
                                         extracted={"name": "[NOMBRE]", "is_single": True, "profession": "sistemas"})]})
    ya_saludo(d)
    res = await d.say("Soy soltero, soy [NOMBRE]. En sistemas, 46;ñ años")
    t = all_text(res)
    assert not any("faltan" in x for x in t) and servicio.FOTOS in t


# ───────────────────────── 3. возраст девушек ─────────────────────────

@pytest.mark.asyncio
async def test_event_women_ages_29_50(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"edad": [("buscar", "edad de las mujeres del evento"),
                                                       r(["Las chicas del evento tienen entre 29 y 50 años."])]})
    ya_saludo(d)
    res = await d.say("¿qué edad tienen las chicas del evento?")
    assert "29 y 50" in unido(res) and not res.get("sin_respuesta")
    assert "event_women_ages" in [f["id"] for f in g.ultimas_fichas()]


@pytest.mark.asyncio
async def test_event_ages_not_in_agency(monkeypatch):
    d, g = dialogo(monkeypatch, guion={"edad": [r(["Las mujeres tienen entre 29 y 50 años."])]})
    en_agencia(d, invitado=True)
    res = await d.say("¿qué edad tienen las chicas?")
    assert "29" not in unido(res) and "50" not in unido(res)


@pytest.mark.asyncio
async def test_agency_6000_not_in_event(monkeypatch):
    d, g = dialogo(monkeypatch, EVENTO, guion={"edad": [r(["En la base hay unas 6,000 mujeres de todas las edades."])]})
    ya_saludo(d)
    res = await d.say("¿qué edad tienen las chicas?")
    assert "6,000" not in unido(res)


@pytest.mark.asyncio
async def test_women_age_unclear_branch_asks_preference(monkeypatch):
    """B01 (начало): ветка не ясна — сначала её «¿Qué te interesa más…?»; про возраст алерта нет."""
    d, g = dialogo(monkeypatch, guion={"religión": [r(["Eso te lo platico en la llamada 😊"])]})
    d._add("lead", "Hola")
    d._add("anna", AUTO_EVENTO, {"source": "auto_greeting"})
    texto = ("Hola una pregunta cual es la edad de las muchachas? Y que religión son? Soy católico y me gustaría "
             "sean católicas también como yo")
    res = await d.say(texto)
    assert interes.PREGUNTA_PREFERENCIA in all_text(res)
    assert not any("edad" in q for q in res.get("sin_respuesta") or [])


def test_new_age_facts_in_seed_and_script():
    from scripts import add_facts_2026_10_26 as sc
    assert BY["event_women_ages"]["confirmado"] and "29 y 50" in BY["event_women_ages"]["contenido_es"]
    assert "6,000" in BY["agency_women_ages"]["contenido_es"] and "fuera de la base" in BY["agency_women_ages"]["contenido_es"]
    assert {"event_women_ages", "agency_women_ages"} <= set(sc.NUEVOS)
    assert "service_women_ages" in agente.EXCLUIDOS
    assert "event_women_ages" in agente.SOLO_EVENTO and "agency_women_ages" in agente.SOLO_AGENCIA


# ───────────────────────── 4. звонок перед ивентом ─────────────────────────

def _evento_listo(d):
    """Лид ивента с анкетой, её просьба о фото уже была."""
    ya_saludo(d)
    d._add("lead", "Soy soltero, soy Raúl. En sistemas, 46 años")
    d._add("anna", servicio.FOTOS)


@pytest.mark.asyncio
async def test_event_full_path_to_booking(monkeypatch):
    """Фото → её приглашение и время в окнах Риты → «sí» → запись 15 минут «Ивент» + имя → имя и почта →
    «Muchas gracias!», ручной режим, алерт с пометкой ивента."""
    d, g = dialogo(monkeypatch, {**EVENTO, "name": "Raúl", "age": 46, "profession": "sistemas"})
    cal = _cal()
    _evento_listo(d)
    r1 = await d.say("", photo=True)
    t1 = all_text(r1)
    assert t1[:2] == [agente.GRACIAS_FOTOS, agenda.INVITA_EVENTO]
    assert t1[2].startswith("estas disponible para una breve video llamada") and t1[2].endswith("hora de Ciudad de México?")
    when = datetime.fromisoformat(r1["agenda"]["when"])
    assert 9 <= when.hour <= 14 and when.weekday() < 5            # окна Риты 07:00–14:00, с 09:00, будни
    r2 = await d.say("sí, perfecto")
    assert cal.created and cal.created[0][0].endswith("Raúl + Slavic Latino Night")
    assert cal.privates[0]["mm_tipo"] == "evento" and cal.privates[0]["mm_assignee"] == "Рита"
    assert cal.minutes == [15] and cal.saved[0]["assignee"] == "Рита"
    assert all_text(r2)[0].startswith("¡Listo! Te confirmo la videollamada") and all_text(r2)[-1] == servicio.NOMBRE_EMAIL
    r3 = await d.say("Raúl Pérez García raul.perez@ejemplo.com")
    assert all_text(r3) == [agenda.LINK_LUEGO] and r3["llamada_lista"] and r3["llamada_evento"]   # ссылки Meet нет (2026-10-27)
    assert not any("Rita" in x for x in t1 + all_text(r2) + all_text(r3))


def _cal():
    return agenda_stub.Calendario.ultimo


@pytest.mark.asyncio
async def test_real_answer_si_and_duration_asks_again_then_books(monkeypatch):
    """L032: «¿Qué tal, Ana? … Sí, me parece bien que agendemos… ¿Cuánto tiempo necesitas…?» на наше время —
    запись и «Dura unos 15 minutos 😊»."""
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 46, "profession": "sistemas", "photo_received": True})
    cal = _cal()
    ya_saludo(d)
    d._add("anna", agenda.INVITA_EVENTO)
    d._add("anna", agenda.oferta_texto(datetime(2026, 10, 27, 11, 0, tzinfo=agenda.CDMX), "evento"))
    res = await d.say("¿Qué tal, Ana? ¿Cómo estás? Sí, me parece bien que agendemos una pregunta. ¿Cuánto tiempo "
                      "necesitas para esa breve videollamada?")
    t = all_text(res)
    # согласие вместе с вопросом — не запись: ответ и переспрос того же времени (решение владелицы 2026-10-27)
    assert t == ["Dura unos 15 minutos 😊", "¿Te queda bien entonces el martes 27 de octubre a las 11:00 AM, hora de Ciudad de México?"]
    assert not cal.created
    r2 = await d.say("sí")
    assert cal.created and cal.minutes == [15] and all_text(r2)[-1] == servicio.NOMBRE_EMAIL


@pytest.mark.asyncio
async def test_event_no_rita_windows_anna_windows_and_alert(monkeypatch):
    sin_rita = {k: v for k, v in AGENTE.items() if not k.startswith("assignee_rita")}
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 46, "profession": "sistemas"}, settings=sin_rita)
    _evento_listo(d)
    res = await d.say("", photo=True)
    assert res.get("agenda") and agenda.ALERTA_SIN_RITA in (res.get("agenda_alerta") or "")


@pytest.mark.asyncio
async def test_event_rita_busy_next_slot(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 46, "profession": "sistemas"})
    cal = _cal()
    cal.busy[datetime(2026, 10, 26, 11, 0, tzinfo=agenda.CDMX)] = {"Рита"}
    _evento_listo(d)
    res = await d.say("", photo=True)
    assert datetime.fromisoformat(res["agenda"]["when"]) == datetime(2026, 10, 26, 12, 0, tzinfo=agenda.CDMX)


@pytest.mark.asyncio
async def test_event_refuses_call_gets_ticket_page(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 46, "profession": "sistemas", "photo_received": True})
    ya_saludo(d)
    d._add("anna", agenda.INVITA_EVENTO)
    d._add("anna", agenda.oferta_texto(datetime(2026, 10, 27, 11, 0, tzinfo=agenda.CDMX), "evento"))
    res = await d.say("no gracias, prefiero no hacer llamada")
    assert rag.BUY_LINK in all_text(res) and not res.get("agenda")


@pytest.mark.asyncio
async def test_event_wants_ticket_right_away_no_call(monkeypatch):
    link = AGENTE["event_link"]
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 46, "profession": "sistemas"},
                   guion={"boleto": [r([f"Claro, aquí compras tu boleto: {link}"])]})
    _evento_listo(d)
    res = await d.say("quiero comprar el boleto ya, ¿me pasas el link?", photo=True)
    assert any(link in x for x in all_text(res)) and agenda.INVITA_EVENTO not in all_text(res)


@pytest.mark.asyncio
async def test_event_reschedule_next_rita_slot(monkeypatch):
    """A15: «Tenemos que reprogramar por favor» — следующий слот в окнах Риты (Аня так и делала)."""
    d, g = dialogo(monkeypatch, EVENTO)
    ya_saludo(d)
    d._add("anna", "estas disponible para una breve video llamada jueves a las 1pm?", {"manual": True, "source": "echo"})
    res = await d.say("Tenemos que reprogramar por favor")
    when = datetime.fromisoformat(res["agenda"]["when"])
    assert "breve video llamada" in all_text(res)[-1] and 9 <= when.hour <= 14


@pytest.mark.parametrize("lead,hist,esperado", [
    (EVENTO, [], "Dura unos 15 minutos 😊"),
    ({"interest": "agency"}, [], "Dura unos 30 minutos 😊"),
    (None, [agenda.INVITA_EVENTO], "Dura unos 15 minutos 😊"),
    (None, [servicio.INVITACION], "Dura unos 30 minutos 😊"),
    (None, [], agente.DURACION_CUAL),
])
@pytest.mark.asyncio
async def test_call_duration_by_branch_or_history(monkeypatch, lead, hist, esperado):
    d, g = dialogo(monkeypatch, lead)
    ya_saludo(d)
    for h in hist:
        d._add("anna", h)
    res = await d.say("¿cuánto dura la videollamada?")
    assert all_text(res)[0] == esperado
    if esperado == agente.DURACION_CUAL:
        assert "minutos" not in unido(res)


@pytest.mark.asyncio
async def test_manager_name_never_sent(monkeypatch):
    enviados = []

    async def send_one(chat_id, text):
        enviados.append(text)
        return True
    monkeypatch.setattr(sender, "render_bubbles", AsyncMock(return_value=["Te va a llamar Rita mañana. ¿Te parece bien?"]))
    monkeypatch.setattr(sender, "send_one", send_one)
    monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(db, "save_outbound", AsyncMock())
    alerta = AsyncMock()
    monkeypatch.setattr(escalation, "notify_error", alerta)
    await sender.send("wa_5215500000004", ["x"])
    assert enviados == ["¿Te parece bien?"]
    alerta.assert_awaited_once()


@pytest.mark.asyncio
async def test_call_ready_alert_event_note(monkeypatch):
    sent = AsyncMock()
    monkeypatch.setattr(escalation, "_send_business_alert", sent)
    await escalation.notify_call_ready({"phone": "wa_5215500000005", "name": "Raúl"}, "x", nombre="Raúl", email="[EMAIL]",
                                       cuando="martes 27 de octubre a las 11:00 AM (hora de CDMX)", evento=True)
    texto = sent.call_args.args[0]
    assert "Ивент" in texto and "15 мин" in texto and "Рита" in texto


@pytest.mark.asyncio
async def test_booking_event_15_min_rita_only(monkeypatch):
    """booking.resolve_and_book(tipo="evento"): только окна Риты, 15 минут, «Ивент» и имя в названии."""
    import tests.agenda_stub as st
    lead = {"phone": "wa_5215500000006", "name": "Raúl"}
    cal = st.Calendario(monkeypatch, lead)
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value=AGENTE))
    when = datetime(2026, 10, 27, 15, 0, tzinfo=booking.CDMX)          # 15:00 — у Ани окно, у Риты нет
    res = await booking.resolve_and_book(lead, when.isoformat(), st.NOW, tipo="evento")
    assert res.outcome == booking.Outcome.OUT_OF_HOURS
    res = await booking.resolve_and_book(lead, when.replace(hour=10).isoformat(), st.NOW, tipo="evento")
    assert res.outcome == booking.Outcome.BOOKED and res.assignee == "Рита"
    assert cal.created[0][0].endswith("+ Slavic Latino Night") and "Raúl" in cal.created[0][0] and cal.minutes == [15]
    assert cal.privates[0]["mm_tipo"] == "evento"


# ───────────────────────── по живому прогону 2026-10-27 (раунд 1) ─────────────────────────

@pytest.mark.asyncio
async def test_first_message_with_content_after_auto_greeting_and_answer(monkeypatch):
    """B02: после автоответа её приветствие и ответ модели, а не только приветствие."""
    d, g = dialogo(monkeypatch, guion={"6000": [r(["El evento es para conocer a varias mujeres eslavas que viven en CDMX."])]})
    d._add("lead", "Hola")
    d._add("anna", AUTO_EVENTO, {"source": "auto_greeting"})
    res = await d.say("$6000 para conocer una chica de afuera")
    t = all_text(res)
    assert t[:3] == SALUDO and "varias mujeres" in t[-1]


@pytest.mark.asyncio
async def test_join_after_greeting_with_period(monkeypatch):
    """B06: «Muy bien, gracias» и «Claro…» после приветствия — через точку."""
    d, g = dialogo(monkeypatch, guion={"guapa": [r(["Muy bien, gracias", "Claro, sin problema."])]})
    res = await d.say("Hola guapa, ¿cómo estás? ¿Podemos hablar?")
    assert "Muy bien, gracias. Claro" in all_text(res)[-1]


@pytest.mark.asyncio
async def test_women_age_unclear_preference_last_no_age_no_anketa(monkeypatch):
    """S5, ход 2: при неясной ветке — без ответа модели про возраст и без анкеты, её уточнение последним."""
    d, g = dialogo(monkeypatch, guion={"religión": [r(["Sobre la edad, en la agencia buscamos según la edad que tú buscas.",
                                                       "Sobre la religión, eso te lo platico en la llamada 😊"], paso="anketa")]})
    ya_saludo(d)
    res = await d.say("Hola una pregunta cual es la edad de las muchachas? Y que religión son?")
    t = all_text(res)
    assert t[-1] == interes.PREGUNTA_PREFERENCIA and not any("edad" in x for x in t) and servicio.ANKETA not in t


@pytest.mark.asyncio
async def test_second_compliment_short_jaja(monkeypatch):
    """S3, ход 3: второй комплимент подряд — «Jaja 😊», не «Déjame confirmarlo…»."""
    d, g = dialogo(monkeypatch, guion={"mirar": [r(["Jaja gracias 😊"])]})
    ya_saludo(d)
    d._add("lead", "Q linda mirada")
    d._add("anna", agente.GRACIAS_PIROPO)
    res = await d.say("Tu forma d mirar siento q puede leer la mente")
    assert all_text(res)[0] == "Jaja 😊" and not res.get("sin_respuesta")


@pytest.mark.asyncio
async def test_ok_after_photo_request_nothing(monkeypatch):
    """S3, ход 5: «Ok» сразу после её просьбы о фото — без повторной просьбы."""
    d, g = dialogo(monkeypatch, {"is_single": True, "age": 45, "profession": "negocio propio"},
                   guion={"Ok": [r(["Cuando tengas las fotos me las mandas por aquí, sin prisa."])]})
    en_agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("Ok")
    assert not all_text(res)


# ───────────────────────── по живому прогону 2026-10-27 (раунд 2, только заглушки) ─────────────────────────

@pytest.mark.asyncio
async def test_event_includes_only_from_fact(monkeypatch):
    """B02: «incluye la entrada, la organización y la selección…» — выдумка, вырезается; из факта — остаётся."""
    d, g = dialogo(monkeypatch, EVENTO, guion={"6000": [r([
        "El evento cuesta $6,000 MXN porque incluye la entrada, la organización y la selección de los invitados.",
        "Las mujeres que asisten ya viven en CDMX y buscan una relación seria."])]})
    ya_saludo(d)
    res = await d.say("$6000 para conocer una chica de afuera")
    t = unido(res)
    assert "organización" not in t and "viven en CDMX" in t
    assert agente.limpiar_frases(["Incluye bebida de bienvenida y botanas."], "x") == ["Incluye bebida de bienvenida y botanas."]


# ───────────────────────── по ревью кода 2026-10-27 ─────────────────────────

@pytest.mark.asyncio
async def test_event_offer_booked_as_event_even_if_route_changes(monkeypatch):
    """Ответ на её время ивента записывается как звонок ивента, даже если ветка сообщения поменялась."""
    d, g = dialogo(monkeypatch, {"name": "Raúl", "is_single": True, "age": 46, "profession": "sistemas",
                                 "photo_received": True})
    cal = _cal()
    ya_saludo(d)
    d._add("anna", agenda.INVITA_EVENTO)
    d._add("anna", agenda.oferta_texto(datetime(2026, 10, 27, 11, 0, tzinfo=agenda.CDMX), "evento"))
    await d.say("sí")
    assert cal.created and cal.created[0][0].endswith("+ Slavic Latino Night") and cal.minutes == [15]
    assert cal.privates[0]["mm_tipo"] == "evento"


@pytest.mark.asyncio
async def test_no_reschedule_slot_without_any_call(monkeypatch):
    """«tendré que posponer» без приглашения и записи — не слот на звонок."""
    d, g = dialogo(monkeypatch, EVENTO, guion={"posponer": [r(["Claro, sin prisa."])]})
    ya_saludo(d)
    res = await d.say("Pero tendré que posponer este hermosa experiencia más adelante")
    assert not res.get("agenda") and all_text(res) == ["Claro, sin prisa."]


@pytest.mark.parametrize("texto", ["no quiero pagar tanto", "mándame el link por aquí", "no quiero a esa hora, mejor el jueves"])
def test_not_call_refusal(texto):
    assert not agente._NO_LLAMADA_RE.search(texto)


@pytest.mark.parametrize("texto", ["no puedo hablar ahorita", "Va, hablamos mañana", "¿con quién puedo hablar para el pago?"])
def test_not_podemos_hablar(texto):
    assert not agente._PODEMOS_HABLAR_RE.search(texto)


@pytest.mark.parametrize("texto", ["qué bonita idea", "qué linda forma de hacerlo"])
def test_not_compliment_to_anna(texto):
    assert not agente._PIROPO_ANNA_RE.search(texto)


@pytest.mark.asyncio
async def test_no_call_invite_after_ticket_link(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 46, "profession": "sistemas", "photo_received": True},
                   guion={"dónde": [r(["Es en Polanco, CDMX."])]})
    ya_saludo(d)
    d._add("anna", rag.BUY_LINK.replace("[event_link]", AGENTE["event_link"]))
    res = await d.say("¿dónde es?")
    assert agenda.INVITA_EVENTO not in all_text(res)


@pytest.mark.asyncio
async def test_booking_with_known_email_goes_manual_and_alert(monkeypatch):
    d, g = dialogo(monkeypatch, {"name": "Raúl", "email": "raul@ejemplo.com", "interest": "agency", "is_single": True,
                                 "age": 46, "profession": "sistemas", "photo_received": True})
    en_agencia(d)
    d._add("anna", agenda.oferta_texto(datetime(2026, 10, 27, 11, 0, tzinfo=agenda.CDMX)))
    res = await d.say("sí")
    assert res.get("llamada_lista") and servicio.NOMBRE_EMAIL not in all_text(res)
