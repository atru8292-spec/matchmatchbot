"""Режим agency_mode='model', правки перед прогоном 3 (решения владелицы 2026-10-26): данные лида в профиль
(модель + запасной разбор кодом), запись на звонок без интереса, «ahorita no» без слота сегодня, «ℹ️» только на
вопрос, без шаблонных хвостов, без двух «gracias» подряд. Модель и календарь — заглушки."""
from __future__ import annotations

from datetime import timedelta

import pytest

import agenda
import ai_conversation as rag
import servicio
from tests import agenda_stub
from tests.agenda_stub import NOW
from tests.test_agencia_modelo_2026_10_26 import MODEL, TEMPLATES, VENTANAS, _mem_bot, m, scripted
from tests.test_rag_e2e import Dialog, all_text

SALUDO_SIN_DATOS = m(["¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.",
                      "Puedo presentarte personalmente mujeres que seleccione para ti. ¿Qué estás buscando?"])
PIDE_DATOS = m(["¡Qué bien! Platícame de ti: ¿eres soltero, cuántos años tienes y a qué te dedicas?"])


# ───────────────────────── 1. данные лида в профиль ─────────────────────────

def test_datos_validos():
    ok = rag.datos_validos({"age": 36, "is_single": True, "profession": "arquitecto", "name": "Andrés",
                            "email": " Andres@Gmail.com "})
    assert ok == {"age": 36, "is_single": True, "profession": "arquitecto", "name": "Andrés",
                  "email": "andres@gmail.com"}
    assert rag.datos_validos({"age": 150, "email": "andres@", "name": "no sé 123", "profession": "?"}) == {}
    assert rag.datos_validos({"age": 16}) == {"age": 16}, "младше 18 — не выбрасываем: это блок по возрасту"
    assert rag.datos_validos({"is_single": "quizá"}) == {}


def test_datos_de_texto_respuesta_y_explicito():
    mem = _mem_bot("Platícame de ti: ¿eres soltero, cuántos años tienes y a qué te dedicas?")
    assert rag.datos_de_texto("soltero, 36, arquitecto", mem) == {"is_single": True, "age": 36,
                                                                  "profession": "arquitecto"}
    sin_pregunta = _mem_bot("Puedo presentarte personalmente mujeres que seleccione para ti.")
    assert rag.datos_de_texto("busco una doctora, algo serio", sin_pregunta) == {}
    assert rag.datos_de_texto("Genial, gracias", sin_pregunta) == {}
    assert rag.datos_de_texto("tengo 41 años y me dedico a las ventas", sin_pregunta) == {"age": 41, "profession": "ventas"}
    assert "is_single" not in rag.datos_de_texto("estoy casado", mem), "«нет» кодом не ставим"


@pytest.mark.parametrize("texto", ["tengo 20 minutos", "tengo 80 mil de presupuesto", "Buenas", "Saludos",
                                   "trabajo de lunes a viernes", "Sí, cuánto cuesta?"])
def test_datos_de_texto_no_false_positives(texto):
    """Ревью 2026-10-26: «tengo 20 minutos» — не возраст (и не блок), «Buenas» — не имя, «Sí» — не «холост»."""
    mem = _mem_bot("Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍")
    assert rag.datos_de_texto(texto, mem) == {}


def test_datos_de_texto_age_out_of_range_left_to_model():
    mem = _mem_bot("Platícame de ti: ¿eres soltero, tu edad, a qué te dedicas?")
    assert "age" not in rag.datos_de_texto("soltero, 25, ingeniero", mem)


def test_alert_kept_for_requests_and_anya_topics():
    assert rag.pregunta_o_pide("pásame el teléfono de una de ellas") and rag.pregunta_o_pide("quiero saber las garantías")
    assert not rag.pregunta_o_pide("soltero, 36, arquitecto") and not rag.pregunta_o_pide("busco pareja eslava")
    mem = {"prior": [{"sender": "anna", "direction": "outbound", "text": "¡Hola! 🤍"}], "ya_hecho": {}, "no_responder": ["garantías"]}
    r = rag.seguro({**rag._result(["x"]), "rag_meta": {}}, [(0, "repite")], mem, "dime de las garantías")
    assert r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_anketa_after_greeting_fills_profile_no_repeat(monkeypatch):
    """«Hola» → «Quiero conocer mujeres rusas…» → «soltero, 36, arquitecto»: модель extracted не вернула,
    профиль заполняет разбор кодом; анкету не переспрашивает, следующий шаг — её FOTOS."""
    d = Dialog(monkeypatch, settings=MODEL)
    seen = scripted(monkeypatch, d, {
        "Hola": [SALUDO_SIN_DATOS],
        "Quiero conocer mujeres rusas, busco pareja": [PIDE_DATOS],
        "soltero, 36, arquitecto": [m([], paso="fotos")]})
    await d.say("Hola")
    assert d.model_calls == [], "первый ответ — её greeting_hola без модели (решение 2026-10-26)"
    r = await d.say("Quiero conocer mujeres rusas, busco pareja")
    assert all_text(r)[-1] == servicio.ANKETA, "её объяснение и анкета кодом (решение 2026-10-26)"
    r = await d.say("soltero, 36, arquitecto")
    ctx = seen[-1]["user"]["modo_agencia"]
    assert ctx["perfil_lead"]["age"] == 36 and ctx["siguiente_paso"]["paso"] == "fotos"
    assert all_text(r) == [servicio.FOTOS]
    assert (d.lead["age"], d.lead["is_single"], d.lead["profession"]) == (36, True, "arquitecto")
    assert not r.get("sin_respuesta"), "лид ни о чём не спрашивал — без «ℹ️»"


@pytest.mark.asyncio
async def test_model_extracted_wins_and_is_validated(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    d._add("anna", "Puedo presentarte personalmente mujeres. Platícame de ti: ¿eres soltero, tu edad, a qué te dedicas?")
    scripted(monkeypatch, d, {"divorciado, 52, médico cirujano": [m(
        [], paso="fotos", extracted={"age": "52", "is_single": True, "profession": "médico cirujano",
                                     "email": "no tengo"})]})
    await d.say("divorciado, 52, médico cirujano")
    assert d.lead["age"] == 52 and d.lead["profession"] == "médico cirujano" and not d.lead.get("email")


def test_esperar_datos_when_asked_recently():
    mem = _mem_bot("Puedo presentarte personalmente mujeres. ¿Cuántos años tienes y a qué te dedicas?")
    assert rag.siguiente_paso({}, mem, "busco pareja eslava") == "esperar_datos"
    assert rag.siguiente_paso({}, _mem_bot(), "Hola") == "saludo"
    assert rag.siguiente_paso({}, _mem_bot(), "Hola, información") == "servicio"


# ───────────────────────── 2. запись без интереса ─────────────────────────

@pytest.mark.asyncio
async def test_booking_without_interest(monkeypatch):
    lead = {"is_single": True, "age": 39, "profession": "contador", "photo_received": True}
    d = Dialog(monkeypatch, lead=lead, settings={**MODEL, **VENTANAS})
    d.lead.pop("interest", None)
    cal = agenda_stub.Calendario(monkeypatch, d.lead)
    d._add("lead", "Hola, información")
    d._add("anna", "Puedo presentarte personalmente mujeres que seleccione para ti.")
    d._add("anna", servicio.INVITACION)
    scripted(monkeypatch, d, {})
    r = await d.say("el jueves a las 10")
    assert len(cal.created) == 1 and d.model_calls == []
    assert all_text(r)[-1] == servicio.NOMBRE_EMAIL


# ───────────────────────── 3. «ahorita no» — не сегодня ─────────────────────────

@pytest.mark.parametrize("texto", ["ahorita no tengo tiempo", "hoy no puedo, ando en el trabajo"])
@pytest.mark.asyncio
async def test_ahorita_no_slot_not_today(monkeypatch, texto):
    d = Dialog(monkeypatch, lead={"interest": "agency", "is_single": True, "age": 39, "profession": "contador",
                                  "photo_received": True}, settings={**MODEL, **VENTANAS})
    agenda_stub.Calendario(monkeypatch, d.lead)
    d._add("anna", "Puedo presentarte personalmente mujeres que seleccione para ti.")
    d._add("anna", servicio.INVITACION)
    scripted(monkeypatch, d, {texto: [m(["Claro, sin problema. Avísame cuando tengas un momento y agendamos la llamada."])]})
    r = await d.say(texto)
    when = (r.get("agenda") or {}).get("when")
    assert when and when[:10] != NOW.date().isoformat(), "слот не в тот же день"
    assert when[:10] == (NOW + timedelta(days=1)).date().isoformat()


def test_no_ahora_detector():
    assert agenda.no_ahora("ahorita no tengo tiempo") and agenda.no_ahora("ahora no puedo")
    assert not agenda.no_ahora("sí tengo tiempo") and not agenda.no_ahora("mañana en la tarde")


@pytest.mark.asyncio
async def test_ahorita_no_templates_unchanged(monkeypatch):
    """Режим templates не трогали: там слот, как раньше, с ближайшего часа."""
    d = Dialog(monkeypatch, lead={"interest": "agency", "is_single": True, "age": 39, "profession": "contador",
                                  "photo_received": True}, settings={**TEMPLATES, **VENTANAS})
    agenda_stub.Calendario(monkeypatch, d.lead)
    p = await agenda.slot_para_modelo(d.lead)
    assert p["agenda"]["when"][:10] == NOW.date().isoformat()


# ───────────────────────── 4. «ℹ️» только на вопрос ─────────────────────────

def test_seguro_alert_only_on_question():
    mem = {"prior": [{"sender": "anna", "direction": "outbound", "text": "¡Hola! 🤍"}], "ya_hecho": {}}
    datos = {"age": 39, "is_single": True, "profession": "contador"}
    r = rag.seguro({**rag._result(["x"]), "rag_meta": {}, "extracted": datos}, [(0, "repite")], mem,
                   "39, soltero, contador")
    assert r["messages"] == [servicio.FOTOS] and not r.get("sin_respuesta"), "её шаг, без «ℹ️» (прогон 4)"
    r = rag.seguro({**rag._result(["x"]), "rag_meta": {}}, [(0, "repite")], mem, "¿es real esto?")
    assert r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_no_info_alert_without_question(monkeypatch):
    d = Dialog(monkeypatch, lead={"interest": "agency"}, settings=MODEL)
    d._add("anna", "Puedo presentarte personalmente mujeres que seleccione para ti. ¿Qué estás buscando?")
    scripted(monkeypatch, d, {"busco pareja seria, quiero formar una familia": [m(
        ["Qué bonito, eso es justo lo que hacemos: buscar a alguien con tus mismos valores."])]})
    r = await d.say("busco pareja seria, quiero formar una familia")
    assert not r.get("sin_respuesta") and servicio.TE_PLATICO not in all_text(r)


# ───────────────────────── 5. шаблонные хвосты ─────────────────────────

@pytest.mark.parametrize("cola", ["Si tienes alguna otra duda del evento o del servicio, dime 😊",
                                  "Cualquier cosa me dices.", "Estoy aquí para lo que necesites.",
                                  "Quedo atenta."])
def test_tail_flagged(cola):
    mem = {"prior": [{"sender": "anna", "direction": "outbound", "text": "¡Hola! 🤍"}], "ya_hecho": {}, "calificacion": {}}
    probs = rag.revision_previa([f"Trabajamos con mujeres de Rusia. {cola}"], mem, {}, "de dónde son?")
    assert probs and probs[0][1] == rag.COLA_PROBLEMA


@pytest.mark.asyncio
async def test_tail_regenerated_once(monkeypatch):
    d = Dialog(monkeypatch, lead={"interest": "agency"}, settings=MODEL)
    d._add("anna", "Puedo presentarte personalmente mujeres que seleccione para ti.")
    seen = scripted(monkeypatch, d, {"de qué países son?": [
        m(["Son de Rusia, Ucrania y Bielorrusia. Estoy aquí para lo que necesites 😊"], fuentes=["service_origin"]),
        m(["Son de Rusia, Ucrania y Bielorrusia."], fuentes=["service_origin"])]})
    r = await d.say("de qué países son?")
    assert d.model_calls.count("de qué países son?") == 2 and "revision_previa" in seen[-1]["user"]
    assert all_text(r) == ["Son de Rusia, Ucrania y Bielorrusia."]


@pytest.mark.asyncio
async def test_tail_twice_sentence_cut_no_alert(monkeypatch):
    d = Dialog(monkeypatch, lead={"interest": "agency"}, settings=MODEL)
    d._add("anna", "Puedo presentarte personalmente mujeres que seleccione para ti.")
    con_cola = m(["Son de Rusia, Ucrania y Bielorrusia. Cualquier cosa me dices."], fuentes=["service_origin"])
    scripted(monkeypatch, d, {"de qué países son?": [con_cola, con_cola]})
    r = await d.say("de qué países son?")
    assert all_text(r) == ["Son de Rusia, Ucrania y Bielorrusia."] and not r.get("sin_respuesta")


def test_prompt_forbids_tails_and_double_thanks():
    txt = open("anna_prompt_agencia_modelo_v1.md", encoding="utf-8").read()
    assert "Si tienes alguna otra duda, dime" in txt and "Nunca dos «gracias» seguidos" in txt
    assert "## Datos del cliente (`extracted`)" in txt


# ───────────────────────── 6. без двух «gracias» подряд ─────────────────────────

def test_sin_doble_gracias():
    assert rag.sin_doble_gracias(["Gracias! 😊", servicio.FOTOS]) == [servicio.FOTOS]
    assert rag.sin_doble_gracias(["¡Gracias! Me da gusto que busques algo serio.", servicio.FOTOS]) == \
        ["Me da gusto que busques algo serio.", servicio.FOTOS]
    assert rag.sin_doble_gracias(["Son de Rusia.", servicio.FOTOS]) == ["Son de Rusia.", servicio.FOTOS]


@pytest.mark.asyncio
async def test_photo_step_single_thanks_even_without_label(monkeypatch):
    """Модель написала своё «Gracias! 😊» с меткой «datos» — перед её FOTOS спасибо одно."""
    d = Dialog(monkeypatch, lead={"interest": "agency"}, settings=MODEL)
    d._add("anna", "Puedo presentarte personalmente mujeres. Platícame de ti: ¿eres soltero, tu edad, a qué te dedicas?")
    scripted(monkeypatch, d, {"39, soltero, contador": [m(
        ["Gracias! 😊", "Y por último, mándame 2 o 3 fotos tuyas por favor"], paso="datos")]})
    r = await d.say("39, soltero, contador")
    assert sum(1 for t in all_text(r) if "gracias" in t.lower()) == 1 and all_text(r)[-1] == servicio.FOTOS
