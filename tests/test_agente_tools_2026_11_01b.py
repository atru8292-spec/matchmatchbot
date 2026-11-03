"""Режим agent, правки владелицы 2026-11-01 (вторые): «да» на предложенный час — запись кодом, без записи звонок не
подтверждается (L019 #5); одно упоминание ивента и одна анкета на ответ, фото не раньше данных (L016 #1); в инструкции
не продавать, без хвостов, без Инстаграма и натяжек, день звонка не раньше анкеты и фото; склейка «спасибо + её текст» —
два пузыря кодом."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import agente_tools as at
import booking
import servicio
from tests.test_agente_tools_2026_10_31 import AJ, CALIF, SALUDO, _cal, agencia, dialogo, fin, revision
from tests.test_rag_e2e import all_text

OFERTA = "Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?"


def _turno(lead=None, texto="", ultimo="", saludo=None, prior=None):
    t = at.Turno({"interest": "agency", **(lead or {})}, {"prior": prior or [], "ultimo_mensaje_anna": ultimo},
                 texto, "servicio", AJ, [], None)
    t.saludo = list(saludo or [])
    return t


# ── 1. «да» на предложенный час — запись кодом ──

@pytest.mark.asyncio
async def test_l019_yes_after_greeting_booked_by_code_without_model(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF)                     # модель не нужна: guion пустой
    agencia(d)
    d._add("anna", OFERTA)
    res = await d.say("Hola Anna! Sí, a las 11:00 AM CDMX me queda perfecto. Quedo atento a tu llamada. 😊")
    t = all_text(res)
    assert _cal().created and res["agenda"]["paso"] == "booked"
    assert t[-1] == servicio.NOMBRE_EMAIL and "nos escuchamos" not in " ".join(t) and not g.contextos


@pytest.mark.parametrize("texto", ["Sí, perfecto", "Hola Anna! Sí", "Buenos días, va", "ok",
                                   "a las 11 me queda perfecto"])
def test_clear_yes_to_offer(monkeypatch, texto):
    from tests import agenda_stub
    monkeypatch.setattr(at.agenda, "ahora", lambda: agenda_stub.NOW)
    assert at.si_a_la_hora(_turno(CALIF, texto, OFERTA)) is not None


@pytest.mark.parametrize("texto", ["Sí, ¿cuánto dura?", "No, a esa hora no puedo", "sí pero mejor otro día",
                                   "a las 12 me queda mejor", "tal vez", "[фото одобрено]"])
def test_not_a_clear_yes(monkeypatch, texto):
    from tests import agenda_stub
    monkeypatch.setattr(at.agenda, "ahora", lambda: agenda_stub.NOW)
    assert at.si_a_la_hora(_turno(CALIF, texto, OFERTA)) is None


def test_no_offer_no_yes():
    assert at.si_a_la_hora(_turno(CALIF, "sí", "¿A qué te dedicas?")) is None


@pytest.mark.parametrize("x", ["Perfecto, nos escuchamos hoy a las 11:00 AM CDMX.", "Te confirmo la llamada.",
                               "Quedamos el lunes entonces.", "Platicamos el lunes a las 11 😊"])
def test_confirmation_regex(x):
    assert at._CONFIRMA_RE.search(x)


@pytest.mark.asyncio
async def test_booking_failed_confirmation_never_sent(monkeypatch):
    async def ocupado(lead, iso, now, tipo="agencia"):
        return SimpleNamespace(outcome=booking.Outcome.BUSY, hours_text=None)
    monkeypatch.setattr(booking, "resolve_and_book", ocupado)
    otra = "Uy, esa hora ya se ocupó 😊 ¿Te busco otra?"
    d, g = dialogo(monkeypatch, CALIF, {"perfecto": [fin(["Perfecto, nos escuchamos el lunes a las 11 😊"]), fin([otra])]})
    agencia(d)
    d._add("anna", OFERTA)
    res = await d.say("Sí, perfecto")
    assert "ocupada" in g.contextos[0]["no_se_pudo_agendar"]["razon"]
    assert "NO está agendada" in g.correcciones[0] and all_text(res) == [otra.replace('¿', '')] and not res.get("agenda")


@pytest.mark.asyncio
async def test_booking_failed_fallback_drops_confirmation(monkeypatch):
    async def ocupado(lead, iso, now, tipo="agencia"):
        return SimpleNamespace(outcome=booking.Outcome.BUSY, hours_text=None)
    monkeypatch.setattr(booking, "resolve_and_book", ocupado)
    d, g = dialogo(monkeypatch, CALIF, {"perfecto": [fin(["Listo, nos escuchamos el lunes a las 11 😊"])]})
    agencia(d)
    d._add("anna", OFERTA)
    res = await d.say("Sí, perfecto")
    assert res["action"] != "silent" and not any("nos escuchamos" in x for x in all_text(res))


# ── 2. одно упоминание ивента, одна анкета, фото не раньше данных (L016 #1) ──

def test_l016_event_and_anketa_twice_with_greeting():
    saludo = ["Hola, soy Anna, fundadora de Match Match Agency 🤍",
              "El 18 de noviembre tenemos Slavic-Latino Connect Night en Polanco, CDMX. Esta vez es una noche de máscaras 🎭",
              "Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍"]
    t = _turno({"interest": "event"}, "Hola, envíame info para participar en alguna noche de conexión", saludo=saludo)
    notas = at.revisar(t, ["El evento es el miércoles 18 de noviembre a las 8:30 PM en Polanco, CDMX.",
                           "¿Eres soltero? ¿Me mandas 2 o 3 fotos tuyas por aquí, por favor?"], {})
    texto = " ".join(notas)
    assert "una sola vez" in texto and "dos veces en la misma respuesta" in texto and "fotos antes de sus datos" in texto


def test_event_once_ok():
    t = _turno({"interest": "event"}, "¿a qué hora empieza?")
    notas = at.revisar(t, ["Empieza a las 8:30 PM 😊"], {})
    assert not any("una sola vez" in n for n in notas)


def test_photos_after_data_ok():
    t = _turno({"is_single": True, "age": 40, "profession": "abogado"}, "listo")
    assert not any("fotos antes" in n for n in at.revisar(t, ["Me mandas fotos tuyas por aquí por favor"], {}))


def test_call_day_not_asked_before_photos():
    t = _turno({"is_single": True, "age": 40, "profession": "abogado"}, "te paso mi instagram")
    notas = at.revisar(t, ["Claro, pásamelo 😊 ¿Te gustaría que la llamada sea hoy o prefieres otro día?"], {})
    assert any("día ni hora" in n for n in notas)


# ── 3. инструкция ──

def test_prompt_no_selling_tails_instagram_stretch_day():
    p = at.PROMPT_PATH.read_text(encoding="utf-8")
    for frase in ("¿Te gustaría saber cómo es el proceso para presentarte a alguien especial?",
                  "si tienes alguna otra", "No ofrezcas Instagram", "muchos de los hombres que",
                  "Día u hora de la llamada antes de tener sus datos y fotos"):
        assert frase in p, frase


# ── 4. склейка «спасибо + её текст» — два пузыря ──

def test_split_thanks_and_her_text():
    t = _turno(CALIF, "[фото одобрено]")
    pegado = "¡Gracias por las fotos! 😊 ¿Tienes tiempo para una llamada y te platico en más detalles cómo este funciona?"
    assert at.separar_pegados(t, [pegado]) == ["¡Gracias por las fotos! 😊", servicio.INVITACION]
    assert at.separar_pegados(t, [servicio.INVITACION]) == [servicio.INVITACION]
    assert at.separar_pegados(t, ["Hola, cómo estás? Bien."]) == ["Hola, cómo estás? Bien."]


@pytest.mark.asyncio
async def test_glued_thanks_not_rewritten(monkeypatch):
    revision(monkeypatch, [])
    pegado = "¡Gracias por las fotos! 😊 " + servicio.INVITACION
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"fotos": [fin([pegado])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("[фото одобрено] ahí van mis fotos")
    assert all_text(res) == ["Gracias por las fotos! 😊", servicio.INVITACION] and not g.correcciones


def test_greeting_fixture_has_event():
    assert any(at._habla_evento(b, _turno()) for b in SALUDO)


# ── правки по ревью ──

@pytest.mark.parametrize("texto", ["Perfecto, mejor a las 12", "Va, a las 12 está bien", "Ok, en la tarde"])
def test_yes_with_other_hour_not_booked(monkeypatch, texto):
    from tests import agenda_stub
    monkeypatch.setattr(at.agenda, "ahora", lambda: agenda_stub.NOW)
    assert at.si_a_la_hora(_turno(CALIF, texto, OFERTA)) is None


def test_event_time_is_not_a_call_offer(monkeypatch):
    from tests import agenda_stub
    monkeypatch.setattr(at.agenda, "ahora", lambda: agenda_stub.NOW)
    ultimo = "El 18 de noviembre a las 8:30 PM es Slavic-Latino Connect Night en Polanco 🎭 ¿quieres ir?"
    assert at.si_a_la_hora(_turno(CALIF, "Sí", ultimo)) is None


def test_model_reservar_needs_clear_yes(monkeypatch):
    from tests import agenda_stub
    monkeypatch.setattr(at.agenda, "ahora", lambda: agenda_stub.NOW)
    t = _turno(CALIF, "¿Podemos el lunes 26 de octubre a las 11:00 AM?", "¿A qué te dedicas?")
    assert not t._consintio(at.datetime.fromisoformat("2026-10-26T11:00:00-06:00"))


@pytest.mark.parametrize("b", ["¿Hablamos mañana a las 11?", "¿Quedamos el lunes a las 11?", "Te espero en el evento 😊"])
def test_offer_question_not_a_confirmation(b):
    notas = at.revisar(_turno(CALIF, "ok"), [b], {})
    assert not any("NO está agendada" in n for n in notas)


def test_her_event_texts_not_counted_as_repeat():
    t = _turno({"interest": "event"}, "¿cuándo es y cuánto cuesta?")
    pr = "El precio de preventa para el 18 de noviembre es de $6,000 MXN"
    t.suyos.append(pr)
    notas = at.revisar(t, ["Es el 18 de noviembre en Polanco 😊", pr], {})
    assert not any("una sola vez" in n for n in notas)


def test_neutral_day_phrase_not_blocked():
    t = _turno({"is_single": True, "age": 40, "profession": "abogado"}, "luego vemos")
    assert not any("día ni hora" in n for n in at.revisar(t, ["No sé qué día te quede mejor, primero tus fotos 😊"], {}))


@pytest.mark.asyncio
async def test_link_failure_after_code_booking_still_confirms(monkeypatch):
    async def falla(self):
        raise RuntimeError("google caído")
    monkeypatch.setattr(at.Turno, "enviar_link", falla)
    d, g = dialogo(monkeypatch, CALIF)
    agencia(d)
    d._add("anna", OFERTA)
    res = await d.say("Sí, perfecto, mi correo es carlos.prueba@ejemplo.com")
    assert _cal().created and len(all_text(res)) == 1 and res["extracted"].get("email") == "carlos.prueba@ejemplo.com"


@pytest.mark.asyncio
async def test_yes_with_email_books_and_sends_link(monkeypatch):
    d, g = dialogo(monkeypatch, CALIF)
    agencia(d)
    d._add("anna", OFERTA)
    res = await d.say("Sí, perfecto, mi correo es carlos.prueba@ejemplo.com")
    assert _cal().created and res.get("llamada_lista") and len(all_text(res)) == 2 and not g.contextos


# ── по живому прогону сценариев 2026-11-01 ──

def test_religion_and_language_need_a_fact():
    t = _turno(CALIF, "¿son católicas? ¿hablan español?")
    notas = at.revisar(t, ["La mayoría no son católicas.", "Algunas hablan español, otras inglés."], {})
    assert sum("religión o idioma" in n for n in notas) == 1 and "católicas" in " ".join(notas)
    assert not any("religión o idioma" in n for n in at.revisar(t, [at.NO_SE], {}))


@pytest.mark.asyncio
async def test_greeting_without_anketa_when_data_given(monkeypatch):
    d, g = dialogo(monkeypatch, {}, {"separado": [fin([servicio.FOTOS])]})
    res = await d.say("Soy separado, tengo 45 años, tengo 2 negocios aquí. Busco pareja")
    t = all_text(res)
    assert servicio.FOTOS in t and not any(at._pide_datos(b, set(at._DATOS)) for b in t)


@pytest.mark.asyncio
async def test_que_tells_model_what_was_not_understood(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {"Qué": [fin(["Perdón, me expliqué mal 😊 ¿Estás soltero?"])]})
    agencia(d)
    await d.say("¿Qué?")
    assert g.contextos[0]["no_te_entendio"]["tu_ultimo_mensaje"] == [servicio.ANKETA]


# ── «роботно» из прогона сценариев: замечания о тоне кодом ──

@pytest.mark.parametrize("b,clave", [
    ("No hay prisa 😊 Si tienes alguna duda del evento, dime.", "colas"),
    ("¿Te gustaría saber cómo es el proceso para presentarte a alguien especial?", "vender"),
    ("Solo necesito tu Instagram para poder seguir con el proceso.", "oficina"),
    ("Perfecto, te propongo el martes.", "oficina"),
    ("Claro, no hay prisa. Cuando estés listo me avisas 😊", "me avisas"),
    ("¿Me mandas fotos o prefieres pasarme tu Instagram?", "Instagram"),
    ("¿Te queda a las 12:00 PM? Si no, también a las 2:00 PM.", "UNA sola hora"),
])
def test_tone_notes(b, clave):
    assert any(clave in n for n in at.tono(_turno(CALIF, "hola"), [b]))


@pytest.mark.parametrize("b", ["Claro, sin problema. Escríbeme cuando tengas tiempo 😊",
                               "Por ahora tengo llamadas de 9am a 4pm, hora de Ciudad de México. ¿Te queda bien el lunes "
                               "a las 11:00 AM?", servicio.INVITACION, "¿Me pasas tu Instagram?"])
def test_tone_ok(b):
    t = _turno(CALIF, "¿Puedo enviarte mi Instagram?")
    assert at.tono(t, [b]) == []


def test_split_glued_end_of_her_text():
    t = _turno(CALIF, "ok")
    b = "Por ahora los eventos son en Ciudad de México y las mujeres que asisten viven aquí o cerca. Y por último, " \
        "mándame unas fotos de ti por favor."
    assert at.separar_pegados(t, [b]) == ["Por ahora los eventos son en Ciudad de México y las mujeres que asisten "
                                          "viven aquí o cerca.", servicio.FOTOS]


@pytest.mark.asyncio
async def test_tone_rewrite_then_best_variant_not_fallback(monkeypatch):
    revision(monkeypatch, [])
    cola = "No hay prisa 😊 Si tienes alguna duda, dime."
    d, g = dialogo(monkeypatch, CALIF, {"luego": [fin([cola])]})
    agencia(d)
    res = await d.say("luego te escribo")
    assert all_text(res)[0] == cola and "colas" in g.correcciones[0]      # не вышло — уходит лучший вариант, не тишина
