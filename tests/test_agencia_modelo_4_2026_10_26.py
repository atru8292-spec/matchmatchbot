"""Режим agency_mode='model', правки после прогона 3 (решения владелицы 2026-10-26): её текст шага вместо
«Te platico…», одна просьба о фото, без одиноких «Va», без канцелярита, слот лиду не раньше 09:00.
Модель, верификатор и календарь — заглушки."""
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

SALUDO_HECHO = "¡Hola! 🤍 Soy Anna. Puedo presentarte personalmente mujeres que seleccione para ti. ¿Qué estás buscando?"
INVENTA = m(["Tenemos 500 mujeres esperando conocerte."])          # число без источника — проверка не пройдёт


def _evasiva(monkeypatch):
    """Верификатор говорит «уклончиво» на любой ответ."""
    inner = rag._chat

    async def chat(model_name, system, user, cost, **kw):
        if model_name == rag.CHECK_MODEL:
            return {"afirmaciones": [], "evasiva": True, "preguntas": []}
        return await inner(model_name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)


def _agencia(monkeypatch, lead=None, settings=MODEL):
    d = Dialog(monkeypatch, lead={"interest": "agency", **(lead or {})}, settings=settings)
    d._add("lead", "Hola")
    d._add("anna", SALUDO_HECHO)
    return d


# ───────────────────────── 1. её текст шага вместо «Te platico» ─────────────────────────

@pytest.mark.asyncio
async def test_busco_pareja_failed_check_sends_her_anketa(monkeypatch):
    d = _agencia(monkeypatch)
    scripted(monkeypatch, d, {"me parece muy interesante lo que hacen": [INVENTA]})
    r = await d.say("me parece muy interesante lo que hacen")
    assert all_text(r) == [servicio.ANKETA] and not r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_data_failed_check_sends_her_fotos(monkeypatch):
    d = _agencia(monkeypatch)
    d._add("anna", servicio.ANKETA)
    scripted(monkeypatch, d, {"39, soltero, contador": [INVENTA]})
    r = await d.say("39, soltero, contador")
    assert all_text(r) == [servicio.FOTOS] and d.lead["age"] == 39


@pytest.mark.asyncio
async def test_photo_failed_check_sends_invitation_with_thanks(monkeypatch):
    d = _agencia(monkeypatch, {"is_single": True, "age": 39, "profession": "contador"})
    d._add("anna", servicio.FOTOS)
    scripted(monkeypatch, d, {"[фото одобрено]": [INVENTA]})
    r = await d.say("", photo=True)
    assert all_text(r) == [rag.PHOTO_THANKS_NO_NAME, servicio.INVITACION]


@pytest.mark.asyncio
async def test_step_text_already_sent_short_ack_and_soft_alert(monkeypatch):
    d = _agencia(monkeypatch, {"is_single": True, "age": 39, "profession": "contador"})
    d._add("anna", servicio.FOTOS)
    d._add("lead", "ahorita te mando")
    d._add("anna", "Va, aquí te espero 😊")
    scripted(monkeypatch, d, {"ando en el trabajo": [INVENTA]})
    r = await d.say("ando en el trabajo")
    assert servicio.FOTOS not in all_text(r) and servicio.TE_PLATICO not in all_text(r)
    assert all_text(r)[0] in rag._ACUSES and r.get("sin_respuesta"), "короткое подтверждение и мягкий «ℹ️»"


@pytest.mark.asyncio
async def test_question_without_facts_still_te_platico(monkeypatch):
    d = _agencia(monkeypatch)
    scripted(monkeypatch, d, {"cuántas mujeres tienen en total?": [INVENTA]})
    r = await d.say("cuántas mujeres tienen en total?")
    assert all_text(r) == [servicio.TE_PLATICO] and r.get("sin_respuesta")


@pytest.mark.asyncio
async def test_evasive_verdict_ignored_when_lead_did_not_ask(monkeypatch):
    """«Уклончивость» верификатора на «busco pareja» не валит ответ: это не вопрос."""
    d = _agencia(monkeypatch)
    scripted(monkeypatch, d, {"me parece muy interesante lo que hacen": [m(["Justo eso hacemos: buscamos a alguien con tus valores."],
                                                        fuentes=["service_what"])]})
    _evasiva(monkeypatch)
    r = await d.say("me parece muy interesante lo que hacen")
    assert all_text(r)[0].startswith("Justo eso hacemos") and d.model_calls.count("me parece muy interesante lo que hacen") == 1


@pytest.mark.asyncio
async def test_evasive_verdict_still_counts_for_question(monkeypatch):
    d = _agencia(monkeypatch)
    scripted(monkeypatch, d, {"y cómo me ayudan?": [m(["Justo eso hacemos."])]})
    _evasiva(monkeypatch)
    await d.say("y cómo me ayudan?")
    assert d.model_calls.count("y cómo me ayudan?") == 2, "вопрос: уклончивый ответ — повторная попытка"


# ───────────────────────── 2. одна просьба о фото ─────────────────────────

@pytest.mark.parametrize("frase", ["Ahora solo me falta una foto tuya para seguir.", "¿Me mandas una foto tuya?",
                                   "Compárteme unas fotos de ti, porfa."])
def test_pide_foto_wider(frase):
    assert rag.pide_foto(frase)


@pytest.mark.parametrize("frase", ["No manejamos un catálogo de fotos; en la llamada te enseño perfiles.",
                                   "Te mando fotos de los eventos pasados en la página."])
def test_pide_foto_not_girls_or_events(frase):
    assert not rag.pide_foto(frase)


@pytest.mark.asyncio
async def test_data_turn_single_photo_request(monkeypatch):
    """Прогон 3, цепочка А: «Ahora solo me falta una foto tuya…» и её FOTOS — теперь одна просьба."""
    d = _agencia(monkeypatch)
    d._add("anna", servicio.ANKETA)
    scripted(monkeypatch, d, {"soltero, 36, arquitecto": [m(
        ["😊 Ahora solo me falta una foto tuya para seguir con el proceso."])]})
    r = await d.say("soltero, 36, arquitecto")
    assert all_text(r) == [servicio.FOTOS]


@pytest.mark.asyncio
async def test_no_second_request_after_fotos_sent(monkeypatch):
    d = _agencia(monkeypatch, {"is_single": True, "age": 36, "profession": "arquitecto"})
    d._add("anna", servicio.FOTOS)
    scripted(monkeypatch, d, {"y cuánto dura la llamada?": [m(
        ["La llamada es corta, unos 15 minutos.", "¿Me mandas tus fotos?"], fuentes=["agency_call_duration"])]})
    r = await d.say("y cuánto dura la llamada?")
    assert not any(rag.pide_foto(t) for t in all_text(r)) and servicio.FOTOS not in all_text(r)


@pytest.mark.asyncio
async def test_para_que_las_fotos_answer_kept(monkeypatch):
    d = _agencia(monkeypatch, {"is_single": True, "age": 36, "profession": "arquitecto"})
    d._add("anna", servicio.FOTOS)
    scripted(monkeypatch, d, {"para qué las fotos?": [m(
        ["Es para conocerte un poco y buscar mejor. ¿Me mandas unas fotos tuyas cuando puedas?"])]})
    r = await d.say("para qué las fotos?")
    assert any(rag.pide_foto(t) for t in all_text(r)), "прямой вопрос лида — можно попросить снова"


@pytest.mark.asyncio
async def test_photo_received_no_request_goes_to_invitation(monkeypatch):
    d = _agencia(monkeypatch, {"is_single": True, "age": 36, "profession": "arquitecto"})
    d._add("anna", servicio.FOTOS)
    scripted(monkeypatch, d, {"[фото одобрено]": [m(["¡Qué buena foto! Mándame otra foto si quieres."],
                                                    paso="invitar")]})
    r = await d.say("", photo=True)
    assert not any(rag.pide_foto(t) for t in all_text(r)) and all_text(r)[-1] == servicio.INVITACION


# ───────────────────────── 3. без одиноких «Va» ─────────────────────────

def test_sin_relleno():
    assert rag.sin_relleno(["Va", servicio.INVITACION]) == [servicio.INVITACION]
    assert rag.sin_relleno(["Ok 👍", "Listo!", servicio.FOTOS]) == [servicio.FOTOS]
    assert rag.sin_relleno(["Va"]) == ["Va"], "единственный пузырь не трогаем"
    assert rag.sin_relleno(["Va, te cuento", "x"]) == ["Va, te cuento", "x"]


@pytest.mark.asyncio
async def test_photo_not_short_reply_no_va(monkeypatch):
    """Прогон 3, цепочка А: на фото модель «¡Perfecto! 😊» — раньше фото считалось короткой репликой,
    зачин срезался до «Va» перед её приглашением."""
    d = _agencia(monkeypatch, {"is_single": True, "age": 36, "profession": "arquitecto"})
    d._add("anna", servicio.FOTOS)
    scripted(monkeypatch, d, {"[фото одобрено]": [m(["¡Perfecto! 😊 Me encanta tu foto."], paso="invitar")]})
    r = await d.say("", photo=True)
    assert "Va" not in all_text(r) and all_text(r)[-1] == servicio.INVITACION
    assert any("foto" in t for t in all_text(r))


# ───────────────────────── 4. канцелярит ─────────────────────────

@pytest.mark.parametrize("frase", ["Tomo nota 😊.", "Voy a tomar nota de eso.", "Para seguir con el proceso, mándame algo.",
                                   "Ya casi, para continuar con el proceso necesito tu foto.", "Anotado.", "Si quieres saber más, dime."])
def test_canceleria_flagged(frase):
    mem = {"prior": [], "ya_hecho": {}, "calificacion": {}}
    probs = rag.revision_previa(["Trabajamos con mujeres de Rusia.", frase], mem, {}, "de dónde son?")
    assert probs and probs[0][0] == 1 and probs[0][1] in (rag.CANCILLERIA_PROBLEMA, rag.COLA_PROBLEMA)


@pytest.mark.asyncio
async def test_canceleria_regenerated_once(monkeypatch):
    d = _agencia(monkeypatch)
    seen = scripted(monkeypatch, d, {"de qué países son?": [
        m(["Tomo nota. Son de Rusia, Ucrania y Bielorrusia."], fuentes=["service_origin"]),
        m(["Son de Rusia, Ucrania y Bielorrusia."], fuentes=["service_origin"])]})
    r = await d.say("de qué países son?")
    assert d.model_calls.count("de qué países son?") == 2 and "revision_previa" in seen[-1]["user"]
    assert all_text(r) == ["Son de Rusia, Ucrania y Bielorrusia."]


def test_prompt_forbids_links_and_office_words():
    txt = open("anna_prompt_agencia_modelo_v1.md", encoding="utf-8").read()
    assert "«Va», «Ok», «Listo»" in txt and "«tomo nota»" in txt and "una sola vez en el diálogo" in txt


# ───────────────────────── 5. слот не раньше 09:00 ─────────────────────────

@pytest.mark.asyncio
async def test_slot_not_before_9_after_ahorita_no(monkeypatch):
    d = _agencia(monkeypatch, {"is_single": True, "age": 39, "profession": "contador", "photo_received": True},
                 settings={**MODEL, **VENTANAS})
    agenda_stub.Calendario(monkeypatch, d.lead)
    d._add("anna", servicio.INVITACION)
    scripted(monkeypatch, d, {"ahorita no tengo tiempo": [m(["Claro, avísame cuando tengas un momento y agendamos la llamada."])]})
    r = await d.say("ahorita no tengo tiempo")
    when = r["agenda"]["when"]
    assert when.startswith((NOW + timedelta(days=1)).date().isoformat() + "T09:00")


@pytest.mark.asyncio
async def test_slot_from_9_on_consent_early_morning(monkeypatch):
    """«Сейчас» 07:00 (окно Ани с 07:00): согласие на звонок — слот не раньше 09:00."""
    temprano = NOW.replace(hour=6)
    d = _agencia(monkeypatch, {"is_single": True, "age": 39, "profession": "contador", "photo_received": True},
                 settings={**MODEL, **VENTANAS})
    agenda_stub.Calendario(monkeypatch, d.lead, now=temprano)
    d._add("anna", servicio.INVITACION)
    scripted(monkeypatch, d, {})
    r = await d.say("sí, tengo tiempo")
    assert int(r["agenda"]["when"][11:13]) >= 9


@pytest.mark.asyncio
async def test_slot_templates_unchanged_early(monkeypatch):
    """Режим templates не трогали: окно с 07:00, как раньше."""
    temprano = NOW.replace(hour=4)
    d = _agencia(monkeypatch, {"is_single": True, "age": 39, "profession": "contador", "photo_received": True},
                 settings={**TEMPLATES, **VENTANAS})
    agenda_stub.Calendario(monkeypatch, d.lead, now=temprano)
    p = await agenda.slot_para_modelo(d.lead)
    assert p["agenda"]["when"][11:13] == "07"


# ───────────────────────── ревью 2026-10-26 ─────────────────────────

@pytest.mark.parametrize("texto,esperado", [("Busco pareja", [servicio.BIENVENIDA, servicio.ANKETA]),
                                            ("Hola, ¿qué es esto?", None)])
@pytest.mark.asyncio
async def test_first_contact_failed_check_her_greeting(monkeypatch, texto, esperado):
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {texto: [INVENTA]})
    r = await d.say(texto)
    if esperado is None:
        # вопрос первым сообщением, ответ модели не прошёл: её greeting_hola, потом «Te platico…» и «ℹ️» (2026-10-26)
        assert all_text(r)[0] == "¡Hola! 🤍" and all_text(r)[-1] == servicio.TE_PLATICO and r.get("sin_respuesta")
    else:
        assert all_text(r) == esperado, "первый ответ — её приветствие, не тишина и не «Te platico»"


@pytest.mark.asyncio
async def test_partial_data_no_compound_anketa(monkeypatch):
    d = _agencia(monkeypatch)
    scripted(monkeypatch, d, {"Soy Carlos, tengo 45 años y me dedico a la medicina": [INVENTA]})
    r = await d.say("Soy Carlos, tengo 45 años y me dedico a la medicina")
    assert servicio.ANKETA not in all_text(r) and all_text(r)[0] in (servicio.GRACIAS,) + rag._ACUSES


@pytest.mark.asyncio
async def test_model_extracted_used_for_step(monkeypatch):
    """Данные, которые вернула только модель, тоже двигают шаг: после них — её FOTOS."""
    d = _agencia(monkeypatch)
    d._add("anna", servicio.ANKETA)
    scripted(monkeypatch, d, {"pues dentista, 50 y sin pareja": [m(
        ["Tenemos 500 mujeres."], extracted={"profession": "dentista", "age": 50, "is_single": True})]})
    r = await d.say("pues dentista, 50 y sin pareja")
    assert all_text(r) == [servicio.FOTOS]


@pytest.mark.asyncio
async def test_photo_request_before_anketa_not_forced(monkeypatch):
    d = _agencia(monkeypatch)
    scripted(monkeypatch, d, {"busco pareja eslava": [m(["¡Qué bien! Mándame una foto tuya y platicamos."])]})
    r = await d.say("busco pareja eslava")
    assert servicio.FOTOS not in all_text(r)


@pytest.mark.parametrize("frase", ["No compartimos fotos ni teléfonos de las chicas.", "Te paso fotos del evento.",
                                   "Pasamos a la llamada cuando quieras."])
def test_pide_foto_review_false_positives(frase):
    assert not rag.pide_foto(frase)


@pytest.mark.asyncio
async def test_question_about_photos_answer_kept(monkeypatch):
    d = _agencia(monkeypatch, {"is_single": True, "age": 36, "profession": "arquitecto"})
    d._add("anna", servicio.FOTOS)
    scripted(monkeypatch, d, {"cuántas fotos?": [m(["Con unas fotos tuyas es suficiente, las que tengas a la mano."])]})
    r = await d.say("cuántas fotos?")
    assert any("fotos tuyas" in t for t in all_text(r))


def test_canceleria_no_false_positives():
    mem = {"prior": [], "ya_hecho": {}, "calificacion": {}}
    assert not rag.revision_previa(["Me encanta, para seguir platicando te propongo una llamada corta."], mem, {}, "ok")
    assert not rag.revision_previa(["Quedó anotada tu llamada para el jueves."], mem, {}, "ok")


@pytest.mark.asyncio
async def test_first_hola_never_reaches_model(monkeypatch):
    """«Hola» первым сообщением — её greeting_hola без модели (решение 2026-10-26), проверке нечего резать."""
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {"Hola": [INVENTA]})
    r = await d.say("Hola")
    assert d.model_calls == [] and len(all_text(r)) == 3
