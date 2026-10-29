"""Звонок — только после квалификации (живой тест …8880, решение владелицы 2026-10-28): «Si, hagamos la llamada»
после ответа на цену сразу получил время, анкета и фото пропущены. Время — только после анкеты и фото. С 2026-10-29
отвечает модель, зная, чего не хватает: анкету уже задавали — своими словами и только недостающее, шаг впервые — её
текст (FOTOS); «¡Claro! 😊» и анкета — только запасной ответ. Модель и календарь — заглушки."""
from __future__ import annotations

import pytest

import agenda
import agente
import servicio
from tests import agenda_stub
from tests.test_agente_2026_10_26 import EVENTO, dialogo, en_agencia, r, ya_saludo
from tests.test_rag_e2e import all_text

CLARO = "¡Claro! 😊"
ANKETA = "Platicame de ti - eres soltero? tu edad? a que te dedicas?"
FOTOS = "Muchas gracias! Y por último, mándame unas fotos de ti por favor"


def _cal():
    return agenda_stub.Calendario.ultimo


def _tras_precio(d):
    """Живой тест: её заготовка про агентство и анкета, лид спросил цену, бот — цена и приглашение."""
    en_agencia(d)
    d._add("lead", "Cuánto cuesta?")
    d._add("anna", servicio.PRECIO)
    d._add("anna", agente.INVITA_PRECIO)


def test_texts_are_annas():
    assert agenda.CLARO == CLARO and servicio.ANKETA == ANKETA and servicio.FOTOS == FOTOS


# ───────────────────────── ветка агентства ─────────────────────────

@pytest.mark.asyncio
async def test_live_bug_yes_to_call_before_anketa(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"hagamos": [r(["Claro, con gusto 😊", "Antes cuéntame, ¿eres soltero y a qué te dedicas?"])]})
    _tras_precio(d)
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res) == ["Claro, con gusto 😊", "Antes cuéntame, ¿eres soltero y a qué te dedicas?"]
    assert not _cal().created and not any("disponible" in t.lower() for t in all_text(res))
    assert g.contextos[-1]["estado_lead"]["llamada"].startswith("todavía no")


@pytest.mark.asyncio
async def test_after_anketa_without_photo_asks_photo(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "ingeniero"},
                   guion={"hagamos": [r(["Claro 😊"])]})
    _tras_precio(d)
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res)[-1] == FOTOS and not _cal().created          # фото впервые — её текст


@pytest.mark.asyncio
async def test_after_anketa_and_photo_time_offered(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "ingeniero",
                                 "photo_received": True})
    _tras_precio(d)
    res = await d.say("Si, hagamos la llamada")
    assert len(all_text(res)) == 1 and all_text(res)[0].startswith("Estás disponible ")
    assert res["agenda"]["paso"] == "oferta"


@pytest.mark.asyncio
async def test_anketa_and_yes_in_one_message(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    _tras_precio(d)
    g.guion["Soy soltero"] = [r(["Claro 😊"])]
    res = await d.say("Si, hagamos la llamada. Soy soltero, tengo 40 años y soy ingeniero")
    assert all_text(res)[-1] == FOTOS and ANKETA not in all_text(res) and not _cal().created


@pytest.mark.asyncio
async def test_partial_anketa_asks_only_missing(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True},
                   guion={"hagamos": [r(["Claro 😊", "¿Eres soltero? ¿Y cuántos años tienes?"])]})
    _tras_precio(d)
    res = await d.say("Si, hagamos la llamada")
    # «soltero» уже известен — этот вопрос не идёт, вопрос о недостающем своими словами остаётся
    assert all_text(res) == ["Claro 😊", "¿Y cuántos años tienes?"]


@pytest.mark.asyncio
async def test_low_income_profession_still_silent(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    _tras_precio(d)
    res = await d.say("Si, hagamos la llamada. Soy soltero, tengo 40 años y soy mesero")
    assert res["action"] == "silent" and res.get("bajo_ingreso") and not _cal().created


@pytest.mark.asyncio
async def test_yes_with_exact_time_before_anketa_not_booked(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"mañana": [r(["Claro, mañana a las 10 te marco."]),
                                     r(["Claro 😊", "Antes platícame, ¿a qué te dedicas?"])]})
    _tras_precio(d)
    res = await d.say("sí, mañana a las 10am")
    # обещание времени до анкеты — повтор генерации с поправкой
    assert all_text(res) == ["Claro 😊", "Antes platícame, ¿a qué te dedicas?"] and not _cal().created
    assert d.model_calls.count("sí, mañana a las 10am") == 2


@pytest.mark.asyncio
async def test_model_accepts_call_before_anketa(monkeypatch):
    """Модель поняла согласие сама (acepta_llamada) — та же проверка перед временем."""
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"platiquemos": [r([], acepta_llamada=True)]})
    _tras_precio(d)
    res = await d.say("me late, platiquemos por teléfono entonces")
    # модель ничего не спросила — запасной: «¡Claro! 😊» и недостающее (анкету уже задавали — её короткие вопросы)
    assert all_text(res) == [CLARO, servicio.P_SOLTERO + " " + servicio.P_EDAD_PROFESION] and not _cal().created


# ───────────────────────── ветка ивента ─────────────────────────

@pytest.mark.asyncio
async def test_event_yes_to_call_before_photo(monkeypatch):
    """Ивент: звонок предлагали, а фото нет — сначала фото (пример: Аня позвала словами без времени)."""
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero"})
    ya_saludo(d)
    d._add("anna", servicio.INVITACION)
    res = await agenda.paso(d.lead, {"ultimo_mensaje_anna": servicio.INVITACION, "prior": []}, "sí", True,
                            llamada="evento")
    assert res["messages"] == [CLARO, FOTOS] and res["agenda"] == {"paso": "calificacion"}


@pytest.mark.asyncio
async def test_gate_single_place_for_offer_and_booking(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    now = agenda_stub.NOW
    r1 = await agenda._proponer(d.lead, now, now)
    r2 = await agenda._reservar(d.lead, now.replace(hour=11), now)
    r3 = await agenda.slot_para_modelo(d.lead, "sí")
    assert r1["messages"] == r2["messages"] == r3["messages"] == [CLARO, ANKETA] and not _cal().created


@pytest.mark.asyncio
async def test_booked_or_offered_before_not_asked_again(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    now = agenda_stub.NOW
    assert agenda.calificacion_pendiente({"videocall_event_id": "ev1"}) is None
    assert agenda.calificacion_pendiente({"_oferta_previa": True}) is None
    res = await agenda._proponer({**d.lead, "_oferta_previa": True}, now, now)
    assert res["agenda"]["paso"] == "oferta"


# ───────────────────────── как человек: известное не спрашиваем, одно и то же не повторяем ─────────────────────────

@pytest.mark.asyncio
async def test_insists_right_after_anketa_no_repeat(monkeypatch):
    """Анкету только что спросили, лид снова про звонок (модель поняла согласие) — ни анкеты повтором, ни времени."""
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"la llamada": [r(["Va 😊"], acepta_llamada=True)]})
    _tras_precio(d)
    res = await d.say("Si, hagamos la llamada")
    assert all_text(res)[-1] == servicio.P_SOLTERO + " " + servicio.P_EDAD_PROFESION
    assert not any("disponible" in t.lower() for t in all_text(res))
    res2 = await d.say("sí, la llamada")
    assert ANKETA not in all_text(res2) and not any("disponible" in t.lower() for t in all_text(res2))
    assert not _cal().created


@pytest.mark.asyncio
async def test_insists_on_bot_path_silent_for_anna(monkeypatch):
    """Код понял согласие (агентство, приглашение рядом), анкета только что спрошена — тишина, ответит Аня."""
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    en_agencia(d)
    d._add("anna", agente.INVITA_PRECIO)
    d._add("lead", "si")
    d._add("anna", CLARO + "\n\n" + ANKETA)
    d._add("anna", agente.INVITA_PRECIO)
    res = await d.say("sí, va")
    assert res["action"] == "silent" and "уже спрошена" in str(res) and not _cal().created


@pytest.mark.asyncio
async def test_insists_after_photo_ask_no_repeat(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency", "is_single": True, "age": 40, "profession": "ingeniero"},
                   guion={"hagamos": [r(["Claro 😊"])]})
    _tras_precio(d)
    assert all_text(await d.say("Si, hagamos la llamada"))[-1] == FOTOS
    res = await d.say("ok, pero mejor la llamada")
    assert res["action"] == "silent" and FOTOS not in all_text(res)


@pytest.mark.asyncio
async def test_insists_with_question_answer_without_repeat(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"dura": [r(["Son unos 30 minutos."])], "hagamos": [r(["Claro 😊"], acepta_llamada=True)]})
    _tras_precio(d)
    await d.say("Si, hagamos la llamada")
    res = await d.say("va, y cuánto dura la llamada?")
    assert ANKETA not in all_text(res) and not any("disponible" in t.lower() for t in all_text(res))


@pytest.mark.asyncio
async def test_answer_from_history_counts(monkeypatch):
    """Ответ на анкету был раньше в истории (модель могла не сохранить в профиль) — анкету не переспрашиваем."""
    d, g = dialogo(monkeypatch, {"interest": "agency"}, guion={"hagamos": [r(["Claro 😊"])]})
    en_agencia(d)
    d._add("lead", "soltero, 40 años, soy ingeniero en sistemas")
    d._add("anna", servicio.PRECIO)
    d._add("anna", agente.INVITA_PRECIO)
    res = await d.say("Si, hagamos la llamada")
    assert ANKETA not in all_text(res) and not _cal().created
    assert all_text(res)[-1] == FOTOS


def test_reader_counts_answered_slots():
    lead = {"_calif": {"tenemos": {"is_single": True, "age": True, "profession": True, "photo": False},
                       "ultimo": agente.INVITA_PRECIO}}
    assert agenda.calificacion_pendiente(lead) == ([CLARO, FOTOS], False)
    agotada = {"_calif": {"tenemos": {}, "pasar": True, "ultimo": agente.INVITA_PRECIO}}
    assert agenda.calificacion_pendiente(agotada) == ([CLARO, ANKETA], True)      # дважды спрашивали — Аня
    assert agenda.calificacion_pendiente({"_calif": {"ultimo": ANKETA}}) == ([CLARO, ANKETA], True)


# ───────────────────────── ревью 2026-10-28 ─────────────────────────

@pytest.mark.asyncio
async def test_partial_answer_with_call_request_asks_rest(monkeypatch):
    """Анкету только что спросили, он ответил частью и просит звонок — спросить остальное, не молчать."""
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    _tras_precio(d)
    d._add("lead", "Si, hagamos la llamada")
    d._add("anna", CLARO + "\n\n" + ANKETA)
    d._add("anna", agente.INVITA_PRECIO)
    res = await agenda.paso({**d.lead, "age": 40, "_calif": {"tenemos": {"age": True}, "nuevo": True,
                                                             "ultimo": CLARO + "\n\n" + ANKETA}},
                            {"ultimo_mensaje_anna": agente.INVITA_PRECIO, "prior": []}, "sí", True)
    assert res["messages"] == [CLARO, "Platicame de ti - eres soltero? a que te dedicas?"]


def test_not_eligible_is_filter_not_question():
    assert agenda.calificacion_pendiente({"_calif": {"no_apto": True}}) == ([], True)


@pytest.mark.asyncio
async def test_too_young_asking_call_filter_not_anketa(monkeypatch):
    """«tengo 20» и просьба о звонке — ни времени, ни анкеты: дальше фильтр возраста (модель и её сценарий)."""
    d, g = dialogo(monkeypatch, {"interest": "agency"},
                   guion={"20": [r(["ok"], extracted={"age": 20})]})
    _tras_precio(d)
    res = await d.say("Si, hagamos la llamada. tengo 20 años")
    assert not _cal().created and ANKETA not in all_text(res)
    assert not any("disponible" in t.lower() or "Platicame" in t for t in all_text(res))


@pytest.mark.asyncio
async def test_insist_silence_keeps_new_data(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"})
    en_agencia(d)
    d._add("anna", agente.INVITA_PRECIO)
    d._add("lead", "si")
    d._add("anna", CLARO + "\n\n" + ANKETA)
    d._add("anna", agente.INVITA_PRECIO)
    res = await d.say("sí, va")
    assert res["action"] == "silent" and "extracted" in res
