"""Аудит 2026-12-11, поток «разговор»: ложное «записала», запись на «déjame checar», ответы Рите, лист ожидания,
«Sí» на карточку, профессия, вставки кода. Модель — заглушки (Guion), календарь — agenda_stub."""
from __future__ import annotations

import pytest

import agenda
import agente_tools as at
import guion_evento
import tg_keyboards as kb
from tests import agenda_stub
from tests.test_agente_tools_2026_10_31 import AJ, SALUDO, Guion, fin
from tests.test_rag_e2e import Dialog, all_text
from tests.test_rita_2026_12_02 import HOY_10

PH = "tg_5550001144"
ENERO = {"event_active": "1", "event_date": "2099-01-13", "event_address": "Ciudad de México",
         "event_price_nonmember": "6000"}
CALIF = {"interest": "event", "is_single": True, "age": 35, "profession": "abogado", "photo_received": True}


# ── 2. «я проверю» — не «да» на час звонка ──

@pytest.mark.parametrize("t", ["ok, déjame checar mi agenda y te aviso", "ok lo reviso", "sí, déjame ver si puedo",
                               "sale, déjame ver", "listo, lo reviso", "ok, estoy manejando",
                               "ok, ahorita estoy en el trabajo", "sí, luego te digo", "sí pero no sé"])
def test_stalling_is_not_consent(t):
    assert not agenda.consentimiento_claro(t)


@pytest.mark.parametrize("t", ["sí", "ok", "va", "perfecto", "sí, me queda bien", "claro que sí", "me late la llamada 👍",
                               "👍", "agéndala", "súper", "sí, te confirmo"])
def test_clear_yes_is_consent(t):
    assert agenda.consentimiento_claro(t)


# ── 1. ложное «записала» без reservar ──

@pytest.fixture
def reloj(monkeypatch):
    monkeypatch.setattr(agenda, "ahora", lambda: HOY_10)


def _turno(lead, texto="ok"):
    return at.Turno(dict(lead), {"prior": []}, texto, "evento", AJ, [], None)


def _flag(notas):
    return any("sin reservar" in n for n in notas)


@pytest.mark.parametrize("b", ["listo, agendado para el miércoles 2 de diciembre a las 11:00 AM", "listo, ya quedó 🤍",
                               "ya te agendé", "listo, te reservé ese horario", "perfecto, te espero el miércoles",
                               "va! te agendé el miércoles a las 11", "te llega la invitación a tu correo",
                               "nos vemos mañana a las 11", "gracias! te confirmo la videollamada el miércoles"])
def test_booking_claims_caught_with_offered_hour(reloj, b):
    t = _turno(CALIF)
    slot = HOY_10.replace(hour=11)
    t.slots, t.textos_slot = [slot], [agenda.OFERTA_EVENTO.format(cuando=agenda.cuando_es(slot))]
    assert _flag(at.revisar(t, [b], {})), b


@pytest.mark.parametrize("b", ["y me pasas tu número? asi te tengo agendado", "nos vemos en el evento 🤍",
                               "¿te queda bien el miércoles a las 11?"])
def test_not_booking_claims(reloj, b):
    t = _turno(CALIF)
    slot = HOY_10.replace(hour=11)
    t.slots, t.textos_slot = [slot], [agenda.OFERTA_EVENTO.format(cuando=agenda.cuando_es(slot))]
    assert not _flag(at.revisar(t, [b], {})), b


def test_reschedule_claim_caught_while_new_hour_offered(reloj):
    """Записан, предложен другой час (перенос): «listo, ya quedó» без reservar — нельзя."""
    lead = {**CALIF, "videocall_event_id": "ev1"}
    t = _turno(lead)
    slot = HOY_10.replace(hour=12)
    t.slots, t.textos_slot = [slot], [agenda.OFERTA_EVENTO.format(cuando=agenda.cuando_es(slot))]
    assert _flag(at.revisar(t, ["listo, ya quedó"], {}))
    assert not _flag(at.revisar(_turno(lead), ["perfecto, gracias 🤍"], {}))


# ── диалоги по сценарию Риты ──

def _dlg(monkeypatch, settings=None, guion=None):
    d = Dialog(monkeypatch, lead={"phone": PH, "whatsapp_name": "", "interest": "event"},
               settings={**AJ, **ENERO, **(settings or {})})
    agenda_stub.Calendario(monkeypatch, d.lead, now=agenda_stub.NOW)
    g = Guion(monkeypatch, guion or {})
    d._add("lead", "Hola")
    for b in SALUDO:
        d._add("anna", b)
    return d, g


def _tarjeta(d):
    d._add("lead", kb.INTEREST_LABELS[0])
    for m in guion_evento.tarjeta({**AJ, **ENERO}):
        d._add("anna", m)


def _hasta_fotos(d):
    _tarjeta(d)
    d._add("lead", "Sí")
    d._add("anna", f"{guion_evento.INTRO} ¿Eres soltero?")
    d._add("lead", "si")
    d._add("anna", "¿Tu edad?")
    d._add("lead", "35")
    d._add("anna", "¿A qué te dedicas?")
    d._add("lead", "abogado")
    d._add("anna", guion_evento.FOTOS)
    d.lead.update({"is_single": True, "age": 35, "profession": "abogado"})


# ── 3. календарь не ответил при записи — команде алерт ──

@pytest.mark.asyncio
async def test_calendar_error_on_yes_alerts_team(monkeypatch):
    import booking
    d, g = _dlg(monkeypatch, guion={"sí": [fin(["uy, déjame confirmar el horario y te escribo en un ratito"])]})
    _hasta_fotos(d)
    await d.say("", photo=True)

    async def caido(*a, **k):
        return booking.Result(booking.Outcome.ERROR)
    monkeypatch.setattr(booking, "resolve_and_book", caido)
    r = await d.say("sí")
    assert r.get("agenda_error"), (all_text(r), {k: v for k, v in r.items() if k != "messages"})


# ── 4. ответы Рите не теряются после вопроса посреди анкеты ──

@pytest.mark.asyncio
async def test_question_mid_questionnaire_then_answer_saved(monkeypatch):
    d, g = _dlg(monkeypatch, guion={"cuánto cuesta": [fin(["el boleto cuesta $6,000 MXN", "y cuántos años tienes?"])]})
    _tarjeta(d)
    await d.say("Sí")
    await d.say("si")
    r = all_text(await d.say("¿cuánto cuesta?"))
    assert r[-1] == "¿Tu edad?" and not any(kb.asks_phone(x) for x in r), r      # её вопрос последним, без номера
    r2 = await d.say("35")
    assert d.lead.get("age") == 35 or (r2.get("extracted") or {}).get("age") == 35, all_text(r2)
    assert all_text(r2)[-1] == "¿A qué te dedicas?", all_text(r2)


@pytest.mark.asyncio
async def test_yes_with_data_on_card_keeps_data(monkeypatch):
    d, g = _dlg(monkeypatch)
    _tarjeta(d)
    r = await d.say("sí, 35, abogado")
    assert r["extracted"].get("age") == 35 and r["extracted"].get("profession") == "abogado", r["extracted"]
    assert all_text(r) == [f"{guion_evento.INTRO} ¿Eres soltero?"]


@pytest.mark.asyncio
async def test_question_before_yes_ends_with_card_question(monkeypatch):
    d, g = _dlg(monkeypatch, guion={"cuándo es": [fin(["es el miércoles 13 de enero"])]})
    _tarjeta(d)
    r = await d.say("¿cuándo es?")
    t = all_text(r)
    assert t[-1] == guion_evento.CARD_Q and r.get("tg_keyboard") == "si", t
    assert not any("Platicame de ti" in x or kb.asks_phone(x) for x in t), t
    r2 = await d.say("Sí")                                         # «Sí» — не «холост»: вопрос Риты по порядку
    assert all_text(r2) == [f"{guion_evento.INTRO} ¿Eres soltero?"], all_text(r2)


# ── 5 и 8. ответ на карточку: только отказ от даты — лист ожидания, только «да» — «да» ──

@pytest.mark.parametrize("t", ["no puedo ese día", "no puedo ir", "esa fecha no puedo", "no estoy en cdmx"])
def test_date_refusal_goes_to_waitlist(t):
    r = guion_evento.paso({}, t, [guion_evento.tarjeta({**AJ, **ENERO})[0], guion_evento.CARD_Q], {**AJ, **ENERO}, False)
    assert r and r["espera"] and r["mensajes"][0] == guion_evento.NO_PUEDO


@pytest.mark.parametrize("t", ["no me queda claro", "no puedo abrir el video", "no alcanzo a ver el video",
                               "no puedo hablar ahorita", "claro que no", "quiero saber más", "ok gracias",
                               "va, déjame ver"])
def test_not_yes_not_waitlist_goes_to_model(t):
    sal = [guion_evento.tarjeta({**AJ, **ENERO})[0], guion_evento.CARD_Q]
    assert guion_evento.paso({}, t, sal, {**AJ, **ENERO}, False) is None, t


@pytest.mark.parametrize("t", ["Sí", "si", "sí, me interesa", "claro que sí", "va", "👍", "sí quiero ir", "dale",
                               "sí me interesa mucho", "sí, vamos", "sí me gustaría ir", "sí gracias", "sí, ahí estaré"])
def test_card_yes(t):
    assert guion_evento.es_si(t), t


# ── 9. отказ ответить — не профессия ──

@pytest.mark.parametrize("t", ["prefiero no decir", "no te voy a decir", "eso es privado", "jajaja", "okey", "mmm",
                               "dale", "perfecto", "💌 Servicio personalizado"])
def test_non_answer_is_not_profession(t):
    mem = {"prior": [{"direction": "outbound", "sender": "anna", "text": "¿A qué te dedicas?"}]}
    assert "profession" not in at.respuestas_sueltas(t, mem, {}), t


def test_real_profession_still_saved():
    mem = {"prior": [{"direction": "outbound", "sender": "anna", "text": "¿A qué te dedicas?"}]}
    assert at.respuestas_sueltas("abogado", mem, {}).get("profession") == "abogado"
    assert at.respuestas_sueltas("ingeniero en sistemas", mem, {}).get("profession") == "ingeniero en sistemas"


# ── 10. «sí» на старое предложение, до звонка меньше часа — не записываем ──

@pytest.mark.asyncio
async def test_yes_to_offer_too_close_is_not_booked(monkeypatch):
    d, g = _dlg(monkeypatch, guion={"sí": [fin(["uy, esa hora ya no alcanza"])]})
    _hasta_fotos(d)
    t = all_text(await d.say("", photo=True))
    oferta = agenda.ofrecido(t[-1], agenda.ahora())
    assert oferta
    monkeypatch.setattr(agenda, "ahora", lambda: oferta - __import__("datetime").timedelta(minutes=8))
    await d.say("sí")
    assert not agenda_stub.Calendario.ultimo.created


@pytest.mark.asyncio
async def test_yes_to_fresh_offer_is_booked(monkeypatch):
    d, g = _dlg(monkeypatch)
    _hasta_fotos(d)
    await d.say("", photo=True)
    await d.say("sí")
    assert agenda_stub.Calendario.ultimo.created


# ── 15, 16. обещание — действие системы ──

class _T:
    def __init__(self, ruta="evento", link=None, reserva=None, lead=None):
        self.ruta, self.link, self.reserva, self._l = ruta, link, reserva, lead or {}

    def _lead_q(self):
        return self._l


def test_waitlist_promise_sets_waitlist():
    r = {}
    at.promesas(_T(), ["Qué lástima. Te aviso del próximo evento con tiempo."], r, "no puedo ese día, cuándo es el siguiente?")
    assert r.get("lista_espera")


def test_link_promise_without_link_alerts_team():
    r = {}
    at.promesas(_T(lead={"videocall_event_id": "ev1"}), ["claro!", "en un ratito te mando el link"], r, "y el link?")
    assert r.get("agenda_alerta") == at.ALERTA_LINK
    r2 = {}
    at.promesas(_T(link={"ok": True}, lead={"videocall_event_id": "ev1"}), ["te mando el link"], r2, "y el link?")
    assert "agenda_alerta" not in r2                       # ссылку отправил enviar_link — алерт уже ушел оттуда


def test_let_me_confirm_goes_to_unanswered():
    r = {}
    at.promesas(_T(), ["dejame confirmarlo y te digo"], r, "¿hay estacionamiento?")
    assert r.get("sin_respuesta") == ["¿hay estacionamiento?"]


def test_alert_has_english():
    import textos_en
    assert not textos_en.faltan(textos_en.traducir(at.ALERTA_LINK)), textos_en.traducir(at.ALERTA_LINK)


# ── 17, 19. после карточки — без пересказа ивента; пока висит предложение часа — без просьбы номера ──

@pytest.mark.asyncio
async def test_where_after_card_no_event_retell(monkeypatch):
    d, g = _dlg(monkeypatch, guion={"dónde es": [fin(["es en Ciudad de México"])]})
    _tarjeta(d)
    d._add("lead", "Sí")
    d._add("anna", f"{guion_evento.INTRO} ¿Eres soltero?")
    t = all_text(await d.say("¿dónde es?"))
    assert t[0] == "es en Ciudad de México" and not any("Es una noche para conocer" in x for x in t), t
    assert t[-1] == "¿Eres soltero?", t


@pytest.mark.asyncio
async def test_no_phone_ask_while_offer_pending(monkeypatch):
    d, g = _dlg(monkeypatch, guion={"cuánto dura": [fin(["son unos 15 minutos"])]})
    _hasta_fotos(d)
    await d.say("", photo=True)
    t = all_text(await d.say("¿cuánto dura la llamada?"))
    assert not any(kb.asks_phone(x) for x in t), t


# ── ревью 2026-12-11 ──

@pytest.mark.parametrize("t", ["sí, me interesa mucho", "sí, el 28 puedo", "sí, ahí estaré", "sí me gustaría ir"])
def test_yes_words_are_not_data(t):
    assert at.datos_tras_si(t, {}) == {}, t


@pytest.mark.asyncio
async def test_non_answer_does_not_loop_same_question(monkeypatch):
    d, g = _dlg(monkeypatch, guion={"prefiero": [fin(["claro, sin problema"])]})
    _tarjeta(d)
    d._add("lead", "Sí")
    d._add("anna", f"{guion_evento.INTRO} ¿Eres soltero?")
    d._add("lead", "si")
    d._add("anna", "¿Tu edad?")
    d._add("lead", "35")
    d._add("anna", "¿A qué te dedicas?")
    d.lead.update({"is_single": True, "age": 35})
    t = all_text(await d.say("prefiero no decir"))
    assert "¿A qué te dedicas?" not in t and "profession" not in d.lead, t


@pytest.mark.asyncio
async def test_not_interested_on_card_no_pressure(monkeypatch):
    d, g = _dlg(monkeypatch, guion={"no me interesa": [fin(["entiendo, sin problema 🤍"])]})
    _tarjeta(d)
    r = await d.say("no me interesa")
    assert guion_evento.CARD_Q not in all_text(r) and r.get("tg_keyboard") != "si", all_text(r)


def test_invite_to_current_event_is_not_waitlist():
    r = {}
    at.promesas(_T(), ["te apunto para el evento del martes 13"], r, "quiero ir")
    assert not r.get("lista_espera")


def test_ticket_link_is_not_call_link_promise():
    r = {}
    at.promesas(_T(lead={"videocall_event_id": "ev1"}), ["te mando el link: https://x.mx/boleto"], r, "y el boleto?")
    assert "agenda_alerta" not in r
