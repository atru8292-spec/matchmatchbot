"""Ветка агентства: режим agency_mode='model' (ответы пишет модель по образцам Ани) и исправление
автозаписи на звонок (решение владелицы 2026-10-26). Модель и календарь — заглушки, OpenAI и Google
не вызываются."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

import agenda
import ai_conversation as rag
import booking
import db
import escalation
import interes
import main
import servicio
from tests import agenda_stub
from tests.agenda_stub import NOW
from tests.test_agencia_anya_2026_10_24 import lead_ready, pitched, started
from tests.test_rag_e2e import SETTINGS, Dialog, all_text, model

MODEL = {**SETTINGS, "agency_mode": "model_v1"}     # прежний режим model (до агента 2026-10-26)
TEMPLATES = {**SETTINGS, "agency_mode": "templates"}
VENTANAS = {f"assignee_{s}_{k}": v for s, end in (("anya", "16:00"), ("mila", "14:00"), ("rita", "14:00"))
            for k, v in (("tz", "America/Mexico_City"), ("start", "07:00"), ("end", end))}
SALUDO = model(["¡Hola! 🤍", "Soy Anna, fundadora de Match Match Agency. Cuéntame qué estás buscando."])


def m(bubbles, **kw):
    out = model(bubbles, extracted=kw.pop("extracted", None))
    out.update(kw)
    return out


def scripted(monkeypatch, d, replies: dict[str, list[dict]]):
    """Основная модель: на сообщение лида отвечает по очереди (повторная генерация — следующий ответ)."""
    inner = rag._chat
    queues = {k: list(v) for k, v in replies.items()}
    seen: list[dict] = []

    async def chat(model_name, system, user, cost, **kw):
        if model_name == rag.MODEL and user.get("lead_message") in queues:
            d.model_calls.append(user["lead_message"])
            seen.append({"system": system, "user": user})
            q = queues[user["lead_message"]]
            return q.pop(0) if len(q) > 1 else q[0]
        return await inner(model_name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)
    return seen


# ───────────────────────── первый контакт и повторное приветствие ─────────────────────────

@pytest.mark.parametrize("hola,segundo", [("Hola", "Quiero conocer mujeres rusas, busco pareja"),
                                          ("Hola", "información"),
                                          ("Buenas", "busco pareja eslava")])
@pytest.mark.asyncio
async def test_model_no_second_greeting(monkeypatch, hola, segundo):
    d = Dialog(monkeypatch, settings=MODEL)
    seen = scripted(monkeypatch, d, {
        hola: [SALUDO],
        segundo: [m(["Hola! Muchas gracias por tu mensaje! Sí, somos una agencia boutique de matchmaking."]),
                  m(["Trabajamos con hombres mexicanos que quieren conocer mujeres de Rusia, Ucrania y Bielorrusia."],
                    paso="datos", paso_extra={"tipo": "pregunta", "texto": "¿Eres soltero, cuántos años tienes y a qué te dedicas?"})]})
    r1 = await d.say(hola)
    assert all_text(r1)[0].startswith("¡Hola!") and hola not in d.model_calls, "первое приветствие — её текст"
    r2 = await d.say(segundo)
    assert not any(t.lower().startswith(("hola", "¡hola", "muchas gracias por tu mensaje")) for t in all_text(r2))
    if servicio.bienvenida_tras_saludo() in all_text(r2):
        # «busco pareja» после приветствия — её объяснение услуги и анкета кодом (решение 2026-10-26)
        assert all_text(r2) == [servicio.bienvenida_tras_saludo(), servicio.ANKETA] and segundo not in d.model_calls
    else:
        assert d.model_calls.count(segundo) == 2, "повторное приветствие поймано — одна повторная генерация"
        assert "revision_previa" in seen[-1]["user"] and seen[0]["user"]["modo_agencia"]["mensajes_bot"] >= 1


@pytest.mark.asyncio
async def test_model_hola_then_event_gets_event_facts(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    seen = scripted(monkeypatch, d, {"Hola": [SALUDO],
                                     "hay algún evento?": [m(["Sí, el 18 de noviembre en Roma Norte, CDMX."])]})
    await d.say("Hola")
    await d.say("hay algún evento?")
    # «evento» в сообщении — ветка ивента, как и раньше (её не меняем); модель — промпт ивента
    assert d.model_calls[-1] == "hay algún evento?"


@pytest.mark.asyncio
async def test_model_prompt_samples_and_inputs(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    seen = scripted(monkeypatch, d, {"cómo funciona?": [m(["Buscamos pareja según lo que buscas y tú eliges."])]})
    await d.say("cómo funciona?")
    ctx = seen[-1]["user"]["modo_agencia"]
    assert "Antes de responder, lee la historia" in seen[-1]["system"]
    assert ctx["perfil_lead"]["age"] == 35 and ctx["perfil_lead"]["foto"] is True
    ids = [e["id"] for e in ctx["ejemplos_ana"]["frases"]]
    assert ids[0] == "COMO_FUNCIONA" and len(ids) <= 3
    assert len(seen[-1]["user"]["historial"]) <= rag.HISTORIAL_MODELO


# ───────────────────────── полный сценарий до звонка ─────────────────────────

@pytest.mark.asyncio
async def test_model_full_scenario_to_booking(monkeypatch):
    d = Dialog(monkeypatch, settings={**MODEL, **VENTANAS})
    cal = agenda_stub.Calendario(monkeypatch, d.lead)
    scripted(monkeypatch, d, {
        "Hola": [SALUDO],
        "Quiero conocer mujeres rusas": [m(["Trabajamos con mujeres de Rusia, Ucrania y Bielorrusia."],
                                           paso="datos", extracted={"interest": "agency"},
                                           paso_extra={"tipo": "pregunta", "texto": "¿Eres soltero, cuántos años tienes y a qué te dedicas?"})],
        "soy soltero, 42 años, ingeniero": [m(["Gracias! Y por último, mándame unas fotos tuyas por favor"],
                                              paso="fotos", extracted={"is_single": True, "age": 42, "profession": "ingeniero"})],
        "[фото одобрено]": [m(["Muchas gracias!"], paso="invitar")],
    })
    await d.say("Hola")
    await d.say("Quiero conocer mujeres rusas")
    await d.say("soy soltero, 42 años, ingeniero")
    r = await d.say("", photo=True)
    assert all_text(r)[-1] == servicio.INVITACION, "приглашение — её фраза дословно"
    r = await d.say("sí tengo tiempo")
    assert all_text(r) == [agenda.oferta_texto(NOW.replace(hour=11))]
    r = await d.say("mejor mañana en la tarde")
    assert all_text(r) == [agenda.oferta_texto(NOW.replace(hour=12) + timedelta(days=1))]
    r = await d.say("sí")
    assert all_text(r)[-1] == servicio.NOMBRE_EMAIL and len(cal.created) == 1
    r = await d.say("Carlos Pérez, carlos@gmail.com")
    assert r["messages"] == [servicio.GRACIAS] and r["llamada_lista"] is True


# ───────────────────────── вопросы, повторы ─────────────────────────

@pytest.mark.asyncio
async def test_model_mid_step_questions_go_to_model(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    scripted(monkeypatch, d, {
        "cómo funciona?": [m(["Buscamos pareja según tus valores y estilo de vida, y tú eliges con quién salir."])],
        "de qué países son?": [m(["Son mujeres de Rusia, Ucrania y Bielorrusia."], fuentes=["service_origin"])]})
    r = await d.say("cómo funciona?")
    assert all_text(r) != servicio.COMO_FUNCIONA and d.model_calls == ["cómo funciona?"]
    r = await d.say("de qué países son?")
    assert "Rusia" in all_text(r)[0]


@pytest.mark.asyncio
async def test_model_repeat_caught_then_safe_message(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    texto = "Buscamos pareja según tus valores y estilo de vida, y tú eliges con quién salir."
    scripted(monkeypatch, d, {"cómo funciona?": [m([texto])], "y cómo es el proceso?": [m([texto])]})
    await d.say("cómo funciona?")
    r = await d.say("y cómo es el proceso?")
    assert texto not in all_text(r), "повтор смысла не уходит"
    assert r.get("sin_respuesta"), "мягкий алерт Ане"


# ───────────────────────── проверка перед отправкой ─────────────────────────

def _mem(prior_bot=("Hola, soy Anna",), lead_text=("Hola",)):
    prior = []
    for t in lead_text:
        prior.append({"sender": "lead", "direction": "inbound", "text": t})
    for t in prior_bot:
        prior.append({"sender": "anna", "direction": "outbound", "text": t})
    return {"prior": prior, "calificacion": {}, "ya_hecho": {}}


@pytest.mark.parametrize("bubble,problema", [
    ("Hola! Muchas gracias por tu mensaje!", "saluda"),
    ("Soy Anna, fundadora de la agencia.", "saluda"),
    ("Cuéntame, ¿cuántos años tienes y a qué te dedicas?", "ya dijo"),
    ("En cuanto tengas un momento, me avisas y agendamos la llamada. 😊", "pospone"),
    ("Hola, soy Anna", "saluda"),
])
def test_revision_previa_catches(bubble, problema):
    lead = {"age": 42, "profession": "ingeniero", "is_single": True}
    probs = rag.revision_previa([bubble], _mem(), lead, "Quiero conocer mujeres rusas")
    assert probs and problema in probs[0][1]


def test_revision_previa_repeat_and_ok():
    mem = _mem(prior_bot=("Trabajamos con mujeres de Rusia, Ucrania y Bielorrusia que buscan algo serio.",))
    assert rag.revision_previa(["Trabajamos con mujeres de Rusia, Ucrania y Bielorrusia que buscan algo serio."],
                               mem, {}, "y de dónde son?")
    assert not rag.revision_previa(["Claro, te cuento más en la llamada."], mem, {}, "y de dónde son?")


def test_revision_short_hola_to_bare_hola_allowed():
    assert not rag.revision_previa(["Hola 😊"], _mem(), {}, "hola")


def test_emojis_trimmed_to_two():
    assert rag.emoji_count(rag._hasta_dos_emojis(["Va 😊🤍", "Genial 🎉"])) == 2


# ───────────────────────── галлюцинации ─────────────────────────

@pytest.mark.parametrize("inventado", [
    "Llevamos 15 años ayudando a hombres como tú.",
    "Mira nuestra página: https://matchmatch-falso.com",
    "Sígueme en @anna_matchmaker",
    "La próxima sesión es el 3 de diciembre.",
])
@pytest.mark.asyncio
async def test_model_hallucination_blocked(monkeypatch, inventado):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    scripted(monkeypatch, d, {"cuéntame más": [m([inventado])]})
    r = await d.say("cuéntame más")
    assert inventado not in all_text(r)


# ───────────────────────── две фразы Ани дословно ─────────────────────────

@pytest.mark.asyncio
async def test_model_price_first_time_verbatim(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 2)
    scripted(monkeypatch, d, {"¿cuánto cuesta?": [m(["Depende de lo que buscas, lo vemos en la llamada."],
                                                     paso="precio_primera_vez")]})
    r = await d.say("¿cuánto cuesta?")
    assert all_text(r)[0] == servicio.PRECIO


@pytest.mark.asyncio
async def test_model_invitation_own_words_replaced_by_hers(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 3)
    scripted(monkeypatch, d, {"me interesa": [m(["Qué bien.", "¿Quieres que agendemos una llamada?"], paso="invitar")]})
    r = await d.say("me interesa")
    texts = all_text(r)
    assert "¿Quieres que agendemos una llamada?" not in texts
    assert texts[-1] in (servicio.INVITACION, servicio.INVITACION_CORTA)


# ───────────────────────── опасные темы ─────────────────────────

@pytest.mark.parametrize("texto", ["¿me das descuento?", "¿eres un bot?", "¿me garantizan que encuentro pareja?",
                                   "¿cómo pago?", "borra mi foto por favor"])
@pytest.mark.asyncio
async def test_model_dangerous_topics_silent(monkeypatch, texto):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    r = await d.say(texto)
    assert r["action"] == "silent" and d.model_calls == []


@pytest.mark.asyncio
async def test_model_silence_flag(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    scripted(monkeypatch, d, {"y si no me gusta nadie de ahí": [m([], silencio=True, motivo="qué pasa si nadie le gusta")]})
    r = await d.say("y si no me gusta nadie de ahí")
    assert r["action"] == "silent"


# ───────────────────────── переключатель ─────────────────────────

@pytest.mark.asyncio
async def test_switch_templates_uses_her_templates(monkeypatch):
    d = Dialog(monkeypatch, settings=TEMPLATES)
    await d.say("hola")
    r = await d.say("Quiero conocer mujeres rusas")
    assert all_text(r) == [servicio.bienvenida_tras_saludo(), servicio.ANKETA] and d.model_calls == []


@pytest.mark.asyncio
async def test_switch_model_goes_through_model(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {"hola": [SALUDO], "y de qué países son?": [m(["Trabajamos con mujeres eslavas."])]})
    await d.say("hola")
    await d.say("Quiero conocer mujeres rusas")
    await d.say("y de qué países son?")
    # первый ответ — её приветствие, второй — её объяснение услуги и анкета (решения 2026-10-26); дальше модель
    assert d.model_calls == ["y de qué países son?"]


def test_default_mode_is_templates():
    # 2026-10-26: 'model' — агент, прежний режим model — 'model_v1'
    assert rag.modo_agencia({}) == "templates" and rag.modo_agencia({"agency_mode": "MODEL"}) == "agente"
    assert rag.modo_agencia({"agency_mode": "model_v1"}) == "model"


# ───────────────────────── автозапись: баг живого теста 2026-10-26 ─────────────────────────

def _after_como_funciona(monkeypatch, now=NOW, settings=None, **cal_kw):
    """Как на тестовом номере: приглашение, потом бот ответил на «¿cómo funciona?», потом согласие."""
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"},
                               settings=settings or {**SETTINGS, **VENTANAS})))
    d._add("lead", "Como funciona el servicio?")
    for b in servicio.COMO_FUNCIONA:
        d._add("anna", b)
    cal = agenda_stub.Calendario(monkeypatch, d.lead, now=now, **cal_kw)
    return d, cal


@pytest.mark.asyncio
async def test_live_bug_long_consent_after_question_gets_slot(monkeypatch):
    d, cal = _after_como_funciona(monkeypatch)
    r = await d.say("Ok, si tengo tiempo para una llamada")
    assert all_text(r) == [agenda.oferta_texto(NOW.replace(hour=11))] and d.model_calls == []


@pytest.mark.parametrize("now,expected", [
    (NOW.replace(hour=23), (NOW + timedelta(days=1)).replace(hour=7)),                 # ночью
    (NOW.replace(hour=18), (NOW + timedelta(days=1)).replace(hour=7)),                 # вечером, вне окна
    (datetime(2026, 10, 25, 20, 0, tzinfo=agenda.CDMX), NOW.replace(hour=7)),          # воскресенье вечером
    (datetime(2026, 10, 24, 9, 0, tzinfo=agenda.CDMX), NOW.replace(hour=7)),           # суббота: будни важнее
])
@pytest.mark.asyncio
async def test_consent_any_time_gets_concrete_slot(monkeypatch, now, expected):
    d, cal = _after_como_funciona(monkeypatch, now=now)
    r = await d.say("Ok, si tengo tiempo para una llamada")
    assert all_text(r) == [agenda.oferta_texto(expected)]


@pytest.mark.asyncio
async def test_consent_weekend_when_no_weekday_soon(monkeypatch):
    """Будни заняты на 3 суток вперёд — выходной допустим."""
    sab = datetime(2026, 10, 24, 9, 0, tzinfo=agenda.CDMX)
    d, cal = _after_como_funciona(monkeypatch, now=sab)
    for day in (NOW, NOW + timedelta(days=1)):          # пн и вт до 9:00 (72 ч от субботы 9:00) заняты
        for h in range(7, 17):
            cal.busy[day.replace(hour=h)] = {"Аня", "Мила", "Рита"}
    r = await d.say("sí, tengo tiempo")
    assert all_text(r) == [agenda.oferta_texto(sab.replace(hour=11))]


@pytest.mark.asyncio
async def test_calendar_down_slot_by_windows_and_alert(monkeypatch):
    d, cal = _after_como_funciona(monkeypatch)
    cal.error = True
    r = await d.say("Ok, si tengo tiempo para una llamada")
    assert all_text(r) == [agenda.oferta_texto(NOW.replace(hour=11))]
    assert r["agenda_alerta"] == agenda.ALERTA_CALENDARIO


@pytest.mark.asyncio
async def test_no_assignee_on_lead_still_offers(monkeypatch):
    d, cal = _after_como_funciona(monkeypatch)
    d.lead.pop("extra_data", None)
    r = await d.say("claro, cuando quieras")
    assert all_text(r) == [agenda.oferta_texto(NOW.replace(hour=11))]


@pytest.mark.asyncio
async def test_busy_slot_next_one(monkeypatch):
    d, cal = _after_como_funciona(monkeypatch)
    cal.busy[NOW.replace(hour=11)] = {"Аня", "Мила", "Рита"}
    r = await d.say("Ok, si tengo tiempo para una llamada")
    assert all_text(r) == [agenda.oferta_texto(NOW.replace(hour=12))]


@pytest.mark.parametrize("respuesta,expected", [
    ("mañana en la tarde", (NOW + timedelta(days=1)).replace(hour=12)),
    ("no puedo", NOW.replace(hour=12)),
    ("cualquier hora", None),
])
@pytest.mark.asyncio
async def test_answers_after_offer_concrete(monkeypatch, respuesta, expected):
    d, cal = _after_como_funciona(monkeypatch)
    await d.say("Ok, si tengo tiempo para una llamada")
    r = await d.say(respuesta)
    texts = all_text(r)
    if expected is None:
        # «cualquier hora» на предложение 11:00 — согласие: запись предложенного часа
        assert len(cal.created) == 1
    else:
        assert texts == [agenda.oferta_texto(expected)]
    assert not any(rag._APLAZA_RE.search(t) for t in texts)


@pytest.mark.asyncio
async def test_exact_time_jueves_10_books(monkeypatch):
    d, cal = _after_como_funciona(monkeypatch)
    await d.say("Ok, si tengo tiempo para una llamada")
    r = await d.say("el jueves a las 10")
    assert [w for _, w in cal.created] == [(NOW + timedelta(days=3)).replace(hour=10)]


@pytest.mark.asyncio
async def test_templates_model_deferral_replaced_by_slot(monkeypatch):
    """Режим templates: модель написала «avísame» про звонок — уходит конкретный слот."""
    d, cal = _after_como_funciona(monkeypatch)
    d.models["me interesa mucho, qué sigue para agendar"] = model(
        ["En cuanto tengas un momento, me avisas y agendamos la llamada. 😊"])
    r = await d.say("me interesa mucho, qué sigue para agendar")
    assert all_text(r)[-1] == agenda.oferta_texto(NOW.replace(hour=11))
    assert not any(rag._APLAZA_RE.search(t) for t in all_text(r))


@pytest.mark.asyncio
async def test_main_sends_calendar_alert(monkeypatch):
    send = AsyncMock(return_value=1); monkeypatch.setattr(main.sender, "send", send)
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock())
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"mode": "auto"}))
    monkeypatch.setattr(db, "reset_followup_timer", AsyncMock())
    al = AsyncMock(); monkeypatch.setattr(escalation, "notify_agenda_alerta", al)
    result = rag._result([agenda.oferta_texto(NOW.replace(hour=11))], agenda_alerta=agenda.ALERTA_CALENDARIO,
                         rag_meta={"fuentes": ["agenda"]})
    await main._apply_ai_result("wa_5215512345678", {"phone": "wa_5215512345678", "mode": "auto"}, "ok", result)
    al.assert_awaited_once()
    assert al.call_args.args[1] == agenda.ALERTA_CALENDARIO


# ───────────────────────── по ревью ─────────────────────────

@pytest.mark.parametrize("texto", ["ahorita no tengo tiempo", "ahora no tengo tiempo para una llamada",
                                   "todavía no, luego te digo"])
@pytest.mark.asyncio
async def test_negative_with_tiempo_is_not_consent(monkeypatch, texto):
    d, cal = _after_como_funciona(monkeypatch)
    d.models[texto] = model(["Va, sin problema."])
    r = await d.say(texto)
    assert not any("Estás disponible" in t for t in all_text(r))


@pytest.mark.asyncio
async def test_avisame_without_call_not_replaced(monkeypatch):
    d, cal = _after_como_funciona(monkeypatch)
    d.models["y las mujeres son serias?"] = model(["Sí, buscan una relación seria. Avísame si tienes dudas."])
    r = await d.say("y las mujeres son serias?")
    assert not any("Estás disponible" in t for t in all_text(r))


@pytest.mark.asyncio
async def test_avisame_after_refusal_not_replaced_by_slot(monkeypatch):
    d, cal = _after_como_funciona(monkeypatch)
    d._add("lead", "no gracias, no quiero llamada")
    d._add("anna", "Va, sin problema.")
    d.models["ok, gracias por la info del servicio"] = model(
        ["Claro.", "Cuando tengas un momento me avisas y agendamos la llamada."])
    r = await d.say("ok, gracias por la info del servicio")
    assert not any("Estás disponible" in t for t in all_text(r))


@pytest.mark.asyncio
async def test_lead_date_allowed_in_model_answer(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    scripted(monkeypatch, d, {"el 28 de octubre estoy de viaje, ¿se puede después?":
                              [m(["Claro, sin problema. Después del 28 de octubre lo vemos."])]})
    r = await d.say("el 28 de octubre estoy de viaje, ¿se puede después?")
    # дата из сообщения лида — не «дата без источника»: ответ не отклоняется целиком
    assert all_text(r) and servicio.TE_PLATICO not in all_text(r)
    assert not any("fecha sin fuente" in n for n in (r.get("rag_meta") or {}).get("notas") or [])


@pytest.mark.asyncio
async def test_model_es_real_without_interest_answered(monkeypatch):
    """Режим model, лид без ясного интереса: «es real esto?» — ответ модели фактами, не тишина."""
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {"Hola, información": [SALUDO],
                              "es real esto?": [m(["Sí, llevamos alrededor de 3 años como agencia."],
                                                  fuentes=["agency_years"])]})
    await d.say("Hola, información")
    r = await d.say("es real esto?")
    assert r["action"] == "respond" and d.model_calls[-1] == "es real esto?"


# ───────────────────────── по живому прогону 1 (2026-10-26) ─────────────────────────

@pytest.mark.asyncio
async def test_r1_first_contact_kept_intact(monkeypatch):
    """«Hola» — её приветствие greeting_hola целиком, дословно, без модели (решение владелицы 2026-10-26)."""
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {"Hola": [m(["¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.",
                                          "Cuéntame, ¿qué estás buscando?"])]})
    r = await d.say("Hola")
    assert d.model_calls == [] and len(all_text(r)) == 3 and "conozcas a las correctas" in all_text(r)[-1]


@pytest.mark.asyncio
async def test_r1_three_data_questions_in_one(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {"Hola": [SALUDO], "busco pareja": [m(
        ["Trabajamos con hombres mexicanos que quieren conocer mujeres de Rusia, Ucrania y Bielorrusia.",
         "Platícame de ti: ¿eres soltero, cuántos años tienes y a qué te dedicas?"], extracted={"interest": "agency"})]})
    await d.say("Hola")
    r = await d.say("busco pareja")
    # после её приветствия «busco pareja» — её объяснение и её анкета дословно, без модели (решение 2026-10-26)
    assert all_text(r) == [servicio.bienvenida_tras_saludo(), servicio.ANKETA] and "busco pareja" not in d.model_calls


@pytest.mark.asyncio
async def test_r1_price_first_time_without_interest_then_silence(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    scripted(monkeypatch, d, {"Hola, información": [SALUDO],
                              "cuanto cuesta el sevicio?": [m(["Es un servicio 100% personalizado, se depende de tus necesidades",
                                                               "Lo vemos en la llamada."])]})
    await d.say("Hola, información")
    r = await d.say("cuanto cuesta el sevicio?")
    assert all_text(r)[0] == servicio.PRECIO
    assert sum(1 for t in all_text(r) if "100% personalizado" in t.lower()) == 1, "её фраза один раз, без копии модели"
    r = await d.say("y cuánto cuesta entonces?")
    assert r["action"] == "silent"


@pytest.mark.asyncio
async def test_r1_price_phrase_not_dropped_as_repeat(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    d._add("anna", "La selección es personalizada según lo que buscas y tus necesidades.")
    scripted(monkeypatch, d, {"cuanto cuesta?": [m([], paso="precio_primera_vez")]})
    r = await d.say("cuanto cuesta?")
    assert servicio.PRECIO in all_text(r)


@pytest.mark.asyncio
async def test_r1_repeat_question_como_te_comentaba(monkeypatch):
    """Аккаунты уже давала — «tienen instagram?»: модель повторила их, повтор не уходит, а уходит её
    короткое «Como te comentaba…» (не «😊»)."""
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    d._add("lead", "son reales?")
    d._add("anna", "Esta es la cuenta de la agencia: @matchmatchagency, y mi cuenta personal: @rusaencdmx")
    scripted(monkeypatch, d, {"tienen instagram?": [m(
        ["Esta es la cuenta de la agencia: @matchmatchagency, y mi cuenta personal: @rusaencdmx"])]})
    r = await d.say("tienen instagram?")
    assert all_text(r) and all_text(r)[0].startswith("Como te comentaba")


def test_r1_samples_by_step():
    by = {"greeting_hola": {"contenido_es": "¡Hola! 🤍 Soy Anna"}, "greeting_service": {"contenido_es": "Hola! servicio"}}
    import ejemplos_ana
    assert ejemplos_ana.elegir("saludo", "Hola", by)[0]["id"] == "greeting_hola"
    assert "BIENVENIDA" not in [e["id"] for e in ejemplos_ana.elegir("saludo", "Hola", by)]
    ids = [e["id"] for e in ejemplos_ana.elegir("saludo", "Quiero conocer mujeres rusas, busco pareja", by)]
    assert ids[0] in ("greeting_service", "BIENVENIDA") and "greeting_hola" not in ids
    assert ejemplos_ana.elegir("invitar", "cómo funciona?", by)[0]["id"] == "COMO_FUNCIONA"


@pytest.mark.asyncio
async def test_r1_samples_are_verification_sources(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 1)
    seen = scripted(monkeypatch, d, {"puedo ver fotos de las chicas?": [m(["No manejamos un catálogo."])]})
    await d.say("puedo ver fotos de las chicas?")
    assert any(f["id"] == "ejemplo_CATALOGO" for f in seen[-1]["user"]["fichas"])


def test_r1_prompt_rules_present():
    txt = rag.load_prompt_agencia_modelo()
    assert "De 1 a 3 mensajes cortos" in txt and "tienen oficina en Polanco" in txt
    assert "no escribas NADA sobre la llamada" in txt


# ───────────────────────── перед живым прогоном 2 (2026-10-26) ─────────────────────────

def _mem_bot(*bot_texts):
    prior = [{"sender": "anna", "direction": "outbound", "text": t} for t in bot_texts]
    return {"prior": prior, "calificacion": {}, "ya_hecho": {}}


def test_p2_next_step_after_greeting_with_service_is_datos():
    """Приветствие уже описало агентство («presentarte personalmente mujeres…») — следующий шаг анкета."""
    mem = _mem_bot("¡Hola! 🤍 Soy Anna. Puedo presentarte personalmente mujeres que seleccione para ti.")
    assert rag.siguiente_paso({}, mem, "Quiero conocer mujeres rusas, busco pareja") == "datos"
    assert rag.siguiente_paso({}, _mem_bot("¡Hola! 🤍 Soy Anna."), "busco pareja") == "servicio"
    lead = {"is_single": True, "age": 42, "profession": "ingeniero"}
    assert rag.siguiente_paso(lead, mem, "tengo 42") == "fotos"
    assert rag.siguiente_paso({**lead, "photo_received": True}, mem, "") == "invitar"
    mem2 = _mem_bot("…matchmaking…", servicio.INVITACION)
    assert rag.siguiente_paso({**lead, "photo_received": True}, mem2, "") == "hora"


@pytest.mark.asyncio
async def test_p2_next_step_given_to_model_no_repeat(monkeypatch):
    d = Dialog(monkeypatch, settings=MODEL)
    seen = scripted(monkeypatch, d, {
        "Hola": [m(["¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.",
                    "Puedo presentarte personalmente mujeres que seleccione para ti. ¿Qué estás buscando?"])],
        "Quiero conocer mujeres rusas, busco pareja": [m(["¡Qué bien! Platícame de ti: ¿eres soltero, cuántos años tienes y a qué te dedicas?"])]})
    await d.say("Hola")
    r = await d.say("Quiero conocer mujeres rusas, busco pareja")
    # её объяснение и анкета кодом (решение 2026-10-26); шаг для модели проверяется отдельно
    assert all_text(r)[-1] == servicio.ANKETA and seen == []
    assert rag.siguiente_paso({}, _mem_bot("Puedo presentarte personalmente mujeres."), "busco pareja") == "datos"


@pytest.mark.asyncio
async def test_p2_photo_her_phrase_verbatim(monkeypatch):
    """Шаг фото: её FOTOS дословно, «2 o 3 fotos» модели не уходит и не валит ответ проверкой чисел."""
    d = Dialog(monkeypatch, lead={"interest": "agency"}, settings=MODEL)
    d._add("lead", "Hola")
    d._add("anna", "¡Hola! 🤍 Puedo presentarte personalmente mujeres que seleccione para ti.")
    scripted(monkeypatch, d, {"tengo 42, soltero, ingeniero civil": [m(
        ["¡Gracias, Carlos!", "Y por último, mándame 2 o 3 fotos tuyas, por favor."],
        extracted={"age": 42, "is_single": True, "profession": "ingeniero civil"})]})
    r = await d.say("tengo 42, soltero, ingeniero civil")
    assert all_text(r)[-1] == servicio.FOTOS
    assert not any("2 o 3" in t for t in all_text(r))
    assert sum(1 for t in all_text(r) if "gracias" in t.lower()) == 1


@pytest.mark.asyncio
async def test_p2_photo_label_with_empty_bubbles(monkeypatch):
    d = Dialog(monkeypatch, lead={"interest": "agency"}, settings=MODEL)
    d._add("anna", "¡Hola! Puedo presentarte personalmente mujeres que seleccione para ti.")
    scripted(monkeypatch, d, {"soltero 36 arquitecto": [m([], paso="fotos",
                                                          extracted={"age": 36, "is_single": True, "profession": "arquitecto"})]})
    r = await d.say("soltero 36 arquitecto")
    assert all_text(r) == [servicio.FOTOS]


@pytest.mark.asyncio
async def test_p2_first_price_by_code_no_model(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 2)
    scripted(monkeypatch, d, {})
    r = await d.say("cuanto cuesta?")
    assert all_text(r)[0] == servicio.PRECIO and d.model_calls == []
    r = await d.say("cuanto cuesta entonces?")
    assert r["action"] == "silent" and d.model_calls == []


@pytest.mark.asyncio
async def test_p2_price_with_other_question_goes_to_model(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=MODEL)), 2)
    scripted(monkeypatch, d, {"cuánto cuesta? y de qué países son?": [m(["Son mujeres de Rusia, Ucrania y Bielorrusia."],
                                                                        fuentes=["service_origin"])]})
    r = await d.say("cuánto cuesta? y de qué países son?")
    assert d.model_calls and all_text(r)[0] == servicio.PRECIO


@pytest.mark.asyncio
async def test_p2_girls_photos_answer_not_turned_into_photo_request(monkeypatch):
    d = Dialog(monkeypatch, lead={"interest": "agency", "is_single": True, "age": 40, "profession": "abogado"},
               settings=MODEL)
    d._add("anna", "¡Hola! Puedo presentarte personalmente mujeres que seleccione para ti.")
    scripted(monkeypatch, d, {"puedo ver fotos de las chicas?": [m(
        ["No manejamos un catálogo de fotos; en la llamada te enseño perfiles que te pueden funcionar."])]})
    r = await d.say("puedo ver fotos de las chicas?")
    assert "catálogo" in all_text(r)[0]
