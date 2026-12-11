"""Ветка ивента по сценарию Риты после фото и видео к карточке (тест Арины 2026-12-10).

Было: после фото модель путала порядок («El 13 de enero tenemos…» → «Gracias por las fotos!» → приглашение без
времени звонка). Причины: (1) фраза Риты после «Sí» начинается теми же 60 буквами, что её приглашение на звонок, и
бот считал, что уже звал; (2) ссылки на билет нет — строка со ссылкой на билет с пустым маркером.
Видео ивента пропало вместе с прежним ответом на кнопку «El evento» (карточка Риты 2026-12-07)."""
from __future__ import annotations

import pytest

import agenda
import agente
import agente_tools as at
import guion_evento
import tg_keyboards as kb
from tests import agenda_stub
from tests.test_agente_tools_2026_10_31 import AJ, SALUDO, Guion
from tests.test_rag_e2e import Dialog, all_text

PH = "tg_5550001133"
ENERO = {"event_active": "1", "event_date": "2099-01-13", "event_address": "Ciudad de México",
         "event_price_nonmember": "6000"}


def _dlg(monkeypatch, settings):
    d = Dialog(monkeypatch, lead={"phone": PH, "whatsapp_name": "", "interest": "event"},
               settings={**AJ, **ENERO, **settings})
    agenda_stub.Calendario(monkeypatch, d.lead, now=agenda_stub.NOW)
    g = Guion(monkeypatch, {})                       # модель не нужна: любой её вызов — ошибка теста
    d._add("lead", "Hola")
    for b in SALUDO:
        d._add("anna", b)
    return d, g


def _hasta_fotos(d):
    d._add("lead", kb.INTEREST_LABELS[0])
    for m in guion_evento.tarjeta({**AJ, **ENERO}):
        d._add("anna", m)
    d._add("lead", "Sí")
    d._add("anna", f"{guion_evento.INTRO} ¿Eres soltero?")
    d._add("lead", "si")
    d._add("anna", "¿Tu edad?")
    d._add("lead", "35")
    d._add("anna", "¿A qué te dedicas?")
    d._add("lead", "abogado")
    d._add("anna", guion_evento.FOTOS)
    d.lead.update({"is_single": True, "age": 35, "profession": "abogado"})


def test_rita_intro_is_not_the_call_invite():
    assert not agente._oferta_evento(f"{guion_evento.INTRO} ¿Eres soltero?")
    assert agente._oferta_evento(agenda.INVITA_EVENTO)
    assert agente._oferta_evento("estas disponible para una breve video llamada mañana?")


def test_no_ticket_link_no_ticket_line():
    ts = [agenda.LINK_EVENTO, agenda.INVITA_EVENTO]
    assert at.sin_link_vacio(ts, {"event_link": ""}) == [agenda.INVITA_EVENTO]
    assert at.sin_link_vacio(ts, {"event_link": "https://x.mx/boleto"}) == ts


@pytest.mark.asyncio
async def test_photo_after_rita_script_thanks_link_then_call(monkeypatch):
    d, g = _dlg(monkeypatch, {})
    _hasta_fotos(d)
    t = all_text(await d.say("", photo=True))
    assert t[:2] == [at.GRACIAS_FOTOS_EVENTO, agenda.LINK_EVENTO]
    assert t[2] == agenda.INVITA_EVENTO and t[3].startswith("estas disponible para una breve video llamada")


@pytest.mark.asyncio
async def test_photo_without_ticket_link_thanks_then_call(monkeypatch):
    d, g = _dlg(monkeypatch, {"event_link": ""})
    _hasta_fotos(d)
    t = all_text(await d.say("", photo=True))
    assert t[0] == at.GRACIAS_FOTOS_EVENTO
    assert t[1] == agenda.INVITA_EVENTO and t[2].startswith("estas disponible para una breve video llamada")
    assert not any("[event_link]" in x or "detalles del evento" in x for x in t)


@pytest.mark.asyncio
async def test_event_button_card_then_video_then_question(monkeypatch):
    d, g = _dlg(monkeypatch, {})
    res = await d.say(kb.INTEREST_LABELS[0])
    assert res["messages"] == [res["messages"][0]] and res["messages"][0].startswith(guion_evento.DESCRIPCION)
    assert "\n\nEl evento sería:\n🗓️ " in res["messages"][0]                 # описание и карточка — одно сообщение
    import sender
    assert all(i in sender.un_emoji(res["messages"])[0] for i in ("🗓", "💸", "📍"))   # значки не режутся
    assert res["after_media"] == [guion_evento.CARD_Q]           # вопрос с «Sí» — после видео
    assert res.get("send_event_video") and res.get("tg_keyboard") == "si"


def test_card_without_question_still_counts():
    """Вопрос «¿Quieres ir?» не ушел (лид написал, пока шло видео): «sí» все равно ведет по сценарию."""
    card = guion_evento.tarjeta({**AJ, **ENERO})[0]
    lead = {"interest": "event"}
    r = guion_evento.paso(lead, "sí", [card], {**AJ, **ENERO}, boton_evento=False)
    assert r and r["mensajes"][0].startswith(guion_evento.INTRO)
    assert guion_evento.paso(lead, kb.INTEREST_LABELS[0], [card], {**AJ, **ENERO}, boton_evento=True) is None \
        or not any(m.startswith(guion_evento.TARJETA_INICIO) for m in
                   guion_evento.paso(lead, kb.INTEREST_LABELS[0], [card], {**AJ, **ENERO}, boton_evento=True)["mensajes"])


def test_sent_text_with_filled_link_is_recognized():
    mem = {"historial": []}
    link_txt = agenda.LINK_EVENTO.replace("[event_link]", "https://x.mx/boleto")
    import ai_conversation as rag
    orig = rag._salientes
    try:
        rag._salientes = lambda m: [link_txt]
        assert "invitacion_evento" in at._textos_enviados(mem)
    finally:
        rag._salientes = orig


# ── номер — не «да» на час звонка (тест Арины 2026-12-11) ──

@pytest.mark.asyncio
async def test_offer_turn_does_not_also_ask_number(monkeypatch):
    """Предложение часа и «y me pasas tu número?» — не в одном ответе: он ответит только номером."""
    d, g = _dlg(monkeypatch, {})
    _hasta_fotos(d)
    t = all_text(await d.say("", photo=True))
    assert any("breve video llamada" in x for x in t)
    assert not any(kb.asks_phone(x) for x in t)


@pytest.mark.asyncio
async def test_number_after_offer_reoffers_same_hour_not_booked(monkeypatch):
    d, g = _dlg(monkeypatch, {})
    _hasta_fotos(d)
    oferta = all_text(await d.say("", photo=True))
    r = await d.say("[compartió su número: +525512345678]")
    t = all_text(r)
    assert len(t) == 1 and t[0].startswith("gracias! ¿Te queda bien entonces el ")
    assert "confirmo" not in t[0] and not agenda_stub.Calendario.ultimo.created
    cuando = t[0].split("entonces el ", 1)[1].split(",")[0]
    assert any(cuando in x for x in oferta)                       # тот же час, что предлагали
    r2 = await d.say("sí")
    assert agenda_stub.Calendario.ultimo.created, all_text(r2)    # «да» — записываем


def test_confirmation_with_offered_hour_is_not_an_offer(monkeypatch):
    """«te confirmo la videollamada el <предложенный час>» без reservar — защита ловит, хоть день и час те же."""
    from tests.test_rita_2026_12_02 import HOY_10
    import agenda as ag
    monkeypatch.setattr(ag, "ahora", lambda: HOY_10)
    lead = {"interest": "event", "is_single": True, "age": 35, "profession": "abogado", "photo_received": True}
    t = at.Turno(dict(lead), {"prior": []}, "[compartió su número: +525512345678]", "evento", AJ, [], None)
    slot = HOY_10.replace(hour=11)
    t.slots, t.textos_slot = [slot], [ag.OFERTA_EVENTO.format(cuando=ag.cuando_es(slot))]
    b = f"gracias! te confirmo la videollamada el {ag.cuando_es(slot)}. nos vemos por aquí."
    assert any("sin reservar" in n for n in at.revisar(t, [b], {}))
    assert not any("sin reservar" in n for n in at.revisar(t, [t.textos_slot[0]], {}))   # само предложение — можно


@pytest.mark.asyncio
async def test_no_old_event_description_after_card(monkeypatch):
    """Карточка была — перед «gracias por las fotos!» старое описание ивента не идет (тест Арины 2026-12-11)."""
    d, g = _dlg(monkeypatch, {})
    _hasta_fotos(d)
    t = all_text(await d.say("", photo=True))
    assert t[0] == at.GRACIAS_FOTOS_EVENTO
    assert at.descripcion_evento(d.lead, {"ya_hecho": {"presentacion": True}, "prior": [
        {"direction": "outbound", "sender": "anna", "text": guion_evento.tarjeta({**AJ, **ENERO})[0]}]},
        "evento", {**AJ, **ENERO}) == []
