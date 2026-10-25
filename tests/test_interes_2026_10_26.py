"""Интерес лида по всему разговору (решение 2026-10-26, docs/design_interest_routing_2026-10-26.md).

Модель интереса (interes.clasificar) и основная модель — заглушки; календарь — заглушка
(tests/agenda_stub.py). Ни OpenAI, ни Google не вызываются. Тесты на шесть проблем живого
прогона 26 октября, на факты ивента в ветке агентства (метки подставлены, ивента нет или он прошёл)
и на метки [..] в ответе агентства."""
from __future__ import annotations

import pytest

import agenda
import ai_conversation as rag
import interes
import servicio
from tests import agenda_stub
from tests.test_agencia_anya_2026_10_24 import AGENCIA, lead_ready, pitched, started
from tests.test_rag_e2e import LINK, SETTINGS, Dialog, all_text, model

EVENT_LEAD = {"interest": "event", "name": "Carlos", "is_single": True, "age": 38,
              "profession": "ingeniero", "photo_received": True}


def router(monkeypatch, answers: dict[str, str] | None = None):
    """Заглушка модели интереса: сообщение лида → ответ; список вызовов."""
    calls: list[str] = []

    async def fake(historial, text, viejo, chat, cost):
        calls.append(text)
        return (answers or {}).get(text, "unclear")
    monkeypatch.setattr(interes, "clasificar", fake)
    return calls


def capture_context(monkeypatch, d):
    """Запоминать контекст основной модели (что ей дали в ФАКТАХ)."""
    seen: list[dict] = []
    inner = rag._chat

    async def chat(model_name, system, user, cost, **kw):
        if model_name == rag.MODEL:
            seen.append(user)
        return await inner(model_name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)
    return seen


def after_event_link(monkeypatch, settings=None):
    """Лид ивента дал данные и фото, бот отправил шаг покупки со ссылкой."""
    d = Dialog(monkeypatch, lead=dict(EVENT_LEAD), settings=settings)
    d._add("lead", "Vi el evento")
    d._add("anna", "El [event_date] tenemos Slavic-Latino Connect Night en [event_address].")
    d._add("lead", "Carlos, soltero, 38, ingeniero")
    d._add("anna", "Aquí puedes apartar tu lugar: " + LINK)
    return d


# ───────────────────────── когда зовём модель интереса ─────────────────────────

@pytest.mark.parametrize("text,interest", [
    ("sí", "agency"), ("ok", "event"), ("[фото одобрено]", "agency"), ("Carlos, soltero, 38", "event"),
    ("vi novia rusa en instagram", "agency"), ("¿a qué hora empieza?", "event"),
    ("¿cuánto cuesta?", "event"), ("hola", None), ("Busco una mujer eslava", None),
])
def test_router_not_called(text, interest):
    assert not interes.necesita_modelo(text, interest, "")


@pytest.mark.parametrize("text,interest", [
    ("y hay algún evento?", "agency"), ("no puedo ir en esa fecha, tienen algo más personal?", "event"),
    ("y el servicio personalizado cuánto cuesta?", "event"),
    ("Me interesa el evento y también el servicio", None),
])
def test_router_called(text, interest):
    assert interes.necesita_modelo(text, interest, "")


def test_router_called_on_preference_answer():
    assert interes.necesita_modelo("el evento", "both", interes.PREGUNTA_PREFERENCIA)


def test_code_guard_event_lead_never_leaves_without_service_words():
    """Модель ошиблась (agency), а слов услуги нет — интерес ивента не меняется."""
    assert interes.confirmado("agency", "event", "¿a qué hora empieza?", "", True) is None
    assert interes.confirmado("event", "agency", "¿cómo trabajan?", "", True) is None
    assert interes.confirmado("agency", "event", "tienen algo más personal?", "", True) == "agency"


def test_no_switch_to_event_when_no_event():
    assert interes.confirmado("both", "agency", "y hay algún evento?", "", False) is None
    assert interes.confirmado("event", "agency", "me interesa el evento", "", False) is None


@pytest.mark.asyncio
async def test_router_failure_keeps_interest():
    async def boom(*a, **kw):
        raise RuntimeError("429")
    assert await interes.clasificar([], "y hay algún evento?", "agency", boom, rag.Cost()) == "unclear"


@pytest.mark.asyncio
async def test_pure_event_dialog_never_calls_router(monkeypatch):
    calls = router(monkeypatch, {})
    d = Dialog(monkeypatch)
    await d.say("Vi el evento")
    await d.say("Carlos, soltero, 38, ingeniero")
    await d.say("", photo=True)
    assert calls == [] and d.lead.get("interest") == "event"


# ───────────────────────── проблема 1: агентство → «¿hay algún evento?» ─────────────────────────

@pytest.mark.asyncio
async def test_p1_agency_event_question_real_facts_then_preference(monkeypatch):
    calls = router(monkeypatch, {"y hay algún evento?": "both", "me interesa el evento": "event"})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"})))
    seen = capture_context(monkeypatch, d)
    d.models["y hay algún evento?"] = model(
        ["Sí, el 18 de noviembre tenemos Slavic-Latino Connect Night en Roma Norte, CDMX."],
        fuentes=["event_date_time"])
    r = await d.say("y hay algún evento?")
    assert d.lead["interest"] == "both" and calls == ["y hay algún evento?"]
    ev = [f for f in seen[-1]["fichas"] if f["id"].startswith("event_")]
    fichas = " ".join(f["contenido_es"] for f in ev)
    assert "18 de noviembre" in fichas and "Roma Norte, CDMX" in fichas and "[" not in fichas
    assert "aquí puedes apartar" not in fichas.lower(), "ссылку на билет ветка агентства не получает"
    assert all_text(r)[-1] == interes.PREGUNTA_PREFERENCIA
    r = await d.say("me interesa el evento")
    assert d.lead["interest"] == "event"
    assert rag.CTA_LINK in all_text(r), "данные и фото есть — сразу ссылка на билет, без переспросов"
    assert not any("soltero" in t or "años" in t for t in all_text(r))


@pytest.mark.asyncio
async def test_p1_preference_question_only_once(monkeypatch):
    router(monkeypatch, {"y hay algún evento?": "both", "¿y es en la noche?": "both"})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"})))
    d.models["y hay algún evento?"] = model(["Sí, es el 18 de noviembre en Roma Norte, CDMX."])
    d.models["¿y es en la noche?"] = model(["Sí, empieza a las 8:30 PM."])
    await d.say("y hay algún evento?")
    r = await d.say("¿y es en la noche?")
    assert interes.PREGUNTA_PREFERENCIA not in all_text(r)


@pytest.mark.parametrize("settings", [
    {**SETTINGS, "event_active": "0"},
    {**SETTINGS, "event_date": "2026-01-10"},
], ids=["не активен", "дата прошла"])
@pytest.mark.asyncio
async def test_p1_no_event_honest_and_her_phrase(monkeypatch, settings):
    calls = router(monkeypatch, {"y hay algún evento?": "both"})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=settings)))
    seen = capture_context(monkeypatch, d)
    d.models["y hay algún evento?"] = model(["Por ahora no hay un evento próximo."])
    r = await d.say("y hay algún evento?")
    fichas = " ".join(str(f) for f in seen[-1]["fichas"])
    assert interes.SIN_EVENTO in fichas and "Slavic-Latino" not in fichas and "noviembre" not in fichas
    assert d.lead["interest"] == "agency", "ивента нет — в ивент не переключаем"
    assert all_text(r)[-1] == servicio.MIERCOLES[1]
    assert not any("noviembre" in t for t in all_text(r))


def test_hechos_evento_active_rendered():
    by_id = {r["id"]: r for r in rag.knowledge.load_seed()}
    texts = " ".join(f["contenido_es"] for f in interes.hechos_evento(by_id, SETTINGS, "¿hay evento?"))
    assert "18 de noviembre" in texts and "8:30 PM" in texts and "[" not in texts
    assert "6000" not in texts, "цена ивента — только если спросил"
    priced = " ".join(f["contenido_es"] for f in interes.hechos_evento(by_id, SETTINGS, "¿cuánto cuesta el evento?"))
    assert "6000 MXN" in priced


# ───────────────────────── метки [..] в ответе агентства ─────────────────────────

def _scripted_model(monkeypatch, d, msg, replies):
    """Основная модель на это сообщение отвечает по очереди replies (повторная попытка — второй)."""
    inner = rag._chat
    queue = list(replies)

    async def chat(model_name, system, user, cost, **kw):
        if model_name == rag.MODEL and user.get("lead_message") == msg:
            d.model_calls.append(msg)
            return queue.pop(0) if len(queue) > 1 else queue[0]
        return await inner(model_name, system, user, cost, **kw)
    monkeypatch.setattr(rag, "_chat", chat)


@pytest.mark.asyncio
async def test_label_in_agency_answer_retried(monkeypatch):
    router(monkeypatch, {"y hay algún evento?": "both"})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"})))
    _scripted_model(monkeypatch, d, "y hay algún evento?", [
        model(["Sí, es el [event_date] en Roma Norte, CDMX."]),
        model(["Sí, es el 18 de noviembre en Roma Norte, CDMX."])])
    r = await d.say("y hay algún evento?")
    assert d.model_calls.count("y hay algún evento?") == 2
    assert all_text(r)[0] == "Sí, es el 18 de noviembre en Roma Norte, CDMX."


@pytest.mark.asyncio
async def test_label_in_agency_answer_stripped_after_retry(monkeypatch):
    router(monkeypatch, {"y hay algún evento?": "both"})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"})))
    _scripted_model(monkeypatch, d, "y hay algún evento?", [
        model(["Sí, es en Roma Norte, CDMX [event_theme_phrase]."])])
    r = await d.say("y hay algún evento?")
    assert d.model_calls.count("y hay algún evento?") == 2
    assert all_text(r)[0] == "Sí, es en Roma Norte, CDMX."


# ───────────────────────── проблема 2: ивент → «algo más personal» → запись ─────────────────────────

@pytest.mark.asyncio
async def test_p2_event_to_agency_call_and_booking(monkeypatch):
    router(monkeypatch, {"no puedo ir en esa fecha, tienen algo más personal?": "agency"})
    d = after_event_link(monkeypatch)
    cal = agenda_stub.Calendario(monkeypatch, d.lead)
    d.models["no puedo ir en esa fecha, tienen algo más personal?"] = model(
        ["Claro, también hacemos una búsqueda personalizada para ti.", servicio.INVITACION])
    r = await d.say("no puedo ir en esa fecha, tienen algo más personal?")
    assert d.lead["interest"] == "agency"
    assert servicio.INVITACION.lower() in [t.lower() for t in all_text(r)], "приглашение не вырезано"
    assert not any(t.strip() == "¿Te gustaría?" for t in all_text(r))
    r = await d.say("sí")
    assert all_text(r) == [agenda.oferta_texto(agenda_stub.NOW.replace(hour=11))]
    r = await d.say("sí")
    assert all_text(r)[-1] == servicio.NOMBRE_EMAIL and len(cal.created) == 1


@pytest.mark.asyncio
async def test_dangling_question_removed_in_event_funnel(monkeypatch):
    """Ветка ивента режет приглашение на звонок; висящее «¿Te gustaría?» тоже уходит."""
    d = after_event_link(monkeypatch)
    router(monkeypatch, {})
    d.models["y eso cómo es?"] = model(["Es una noche para conocer en persona a mujeres eslavas.",
                                         "¿Te gustaría? Podemos agendar una llamada."])
    r = await d.say("y eso cómo es?")
    assert not any("¿Te gustaría?" in t for t in all_text(r))


# ───────────────────────── проблема 3: ивент → цена услуги → «sí» ─────────────────────────

@pytest.mark.asyncio
async def test_p3_service_price_from_event_then_yes_books(monkeypatch):
    router(monkeypatch, {"y el servicio personalizado cuánto cuesta?": "agency"})
    d = after_event_link(monkeypatch)
    agenda_stub.Calendario(monkeypatch, d.lead)
    r = await d.say("y el servicio personalizado cuánto cuesta?")
    assert all_text(r) == [servicio.PRECIO, servicio.INVITACION]
    r = await d.say("sí")
    assert all_text(r) == [agenda.oferta_texto(agenda_stub.NOW.replace(hour=11))], \
        "не старый путь «cual es tu nombre…»"


# ───────────────────────── проблема 4: оба сразу ─────────────────────────

@pytest.mark.asyncio
async def test_p4_both_first_message_then_service_question(monkeypatch):
    calls = router(monkeypatch, {"Me interesa el evento y también el servicio": "both",
                                 "cómo funciona el servicio?": "both"})
    d = Dialog(monkeypatch)
    r = await d.say("Me interesa el evento y también el servicio")
    assert d.lead["interest"] == "both"
    assert all_text(r) == interes.AMBOS_PRIMERO
    r = await d.say("cómo funciona el servicio?")
    assert all_text(r)[0] == servicio.COMO_FUNCIONA[0], "ветка агентства, её текст"
    assert interes.PREGUNTA_PREFERENCIA not in all_text(r), "вопрос уже задан"
    assert len(calls) == 2


# ───────────────────────── проблема 5: кодовое слово посреди агентства ─────────────────────────

@pytest.mark.asyncio
async def test_p5_code_word_mid_agency_next_event_step(monkeypatch):
    calls = router(monkeypatch, {})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"})))
    r = await d.say("vi novia rusa en instagram")
    assert d.lead["interest"] == "event" and calls == []
    assert any("Slavic-Latino Connect Night" in t for t in all_text(r))
    assert all_text(r)[-1] == rag.CTA_LINK, "данные и фото есть — ссылка на билет"


@pytest.mark.asyncio
async def test_p5_code_word_without_name_asks_only_name(monkeypatch):
    router(monkeypatch, {})
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())))
    r = await d.say("vi novia rusa en instagram")
    assert "cómo te llamas" in all_text(r)[-1] and "años" not in all_text(r)[-1]


# ───────────────────────── проблема 6: «Muchas gracias!» два хода подряд ─────────────────────────

@pytest.mark.asyncio
async def test_p6_no_double_thanks(monkeypatch):
    router(monkeypatch, {})
    d = started(Dialog(monkeypatch, lead=AGENCIA))
    r = await d.say("Carlos, soltero, 38, ingeniero")
    assert all_text(r) == [servicio.FOTOS]
    r = await d.say("", photo=True)
    assert all_text(r) == [servicio.INVITACION]


# ───────────────────────── по ревью ─────────────────────────

@pytest.mark.parametrize("text", ["busco una mujer con buena personalidad para ir al evento",
                                  "soy entrenador personal, ¿a qué hora empieza?"])
def test_personal_word_does_not_trigger_router_for_event_lead(text):
    assert not interes.necesita_modelo(text, "event", "")


@pytest.mark.asyncio
async def test_switch_to_agency_sets_selected_service(monkeypatch):
    router(monkeypatch, {"y el servicio personalizado cuánto cuesta?": "agency"})
    d = after_event_link(monkeypatch)
    r = await d.say("y el servicio personalizado cuánto cuesta?")
    assert r["extracted"]["interest"] == "agency" and r["extracted"]["selected_service"] == "agency"


@pytest.mark.asyncio
async def test_switch_with_discount_still_silent(monkeypatch):
    router(monkeypatch, {"mejor quiero el evento con descuento": "event"})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"})))
    r = await d.say("mejor quiero el evento con descuento")
    assert r["action"] == "silent"


@pytest.mark.asyncio
async def test_both_no_preference_question_on_booking(monkeypatch):
    router(monkeypatch, {})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "interest": "both", "name": "Carlos"})))
    agenda_stub.Calendario(monkeypatch, d.lead)
    r = await d.say("sí")
    assert all_text(r) == [agenda.oferta_texto(agenda_stub.NOW.replace(hour=11))]
    r = await d.say("sí")
    assert interes.PREGUNTA_PREFERENCIA not in all_text(r)


def test_legacy_both_ticket_buyer_stays_event():
    import memory
    assert memory.ruta({"interest": "both", "funnel_stage": "event_attended"}, "¿dónde es?") == "evento"
    assert memory.ruta({"interest": "both"}, "¿dónde es?") == "servicio"


# ───────────────────────── по живому прогону 2026-10-26 ─────────────────────────

@pytest.mark.parametrize("settings,hay", [(SETTINGS, True), ({**SETTINGS, "event_active": "0"}, False),
                                          ({**SETTINGS, "event_date": "2026-01-10"}, False)],
                         ids=["активен", "не активен", "прошёл"])
@pytest.mark.asyncio
async def test_agency_event_question_gets_event_card(monkeypatch, settings, hay):
    """Без карточки модель агентства писала «ahora no tenemos evento»: теперь карточка с реальными
    данными, а если ивента нет — только «нет ближайшего ивента»."""
    router(monkeypatch, {"y hay algún evento?": "both"})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"}, settings=settings)))
    seen = capture_context(monkeypatch, d)
    d.models["y hay algún evento?"] = model(["Sí."] if hay else ["Por ahora no hay un evento próximo."])
    await d.say("y hay algún evento?")
    card = seen[-1]["evento_actual"]
    assert card["hay_evento"] is hay
    if hay:
        assert card["cuando"] == "miércoles 18 de noviembre, 8:30 PM" and card["lugar"] == "Roma Norte, CDMX"
    else:
        assert "cuando" not in card and card["nota"] == interes.SIN_EVENTO


@pytest.mark.asyncio
async def test_model_invitation_without_question_mark_then_yes_books(monkeypatch):
    """Модель позвала «Si quieres, podemos agendar una llamada…» без «?» — «sí, platícame del
    servicio» это согласие: бот предлагает время."""
    router(monkeypatch, {})
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Carlos"})))
    agenda_stub.Calendario(monkeypatch, d.lead)
    d._add("anna", "Si quieres, podemos agendar una llamada corta y te platico en más detalle cómo funciona.")
    r = await d.say("sí, platícame del servicio")
    assert all_text(r) == [agenda.oferta_texto(agenda_stub.NOW.replace(hour=11))]
