"""Кнопка «✨ Evento y servicio» в Telegram (2026-12-10).

Было: карточка ивента с «¿Quieres ir?» [Sí], как на «El evento». Но интерес «both» ведет ветка подбора (решение
2026-10-26), и «Sí» на карточку уходил в нее: вопросы Риты не шли, ссылку на билет «both» бот не дает.
Стало: её фраза про оба (дата и город ивента, если ивент есть) и вопросы подбора; дальше звонок с Аней.
Модель не вызывается (заглушка без ответов)."""
from __future__ import annotations

import pytest

import guion_evento
import servicio
import tg_keyboards as kb
from tests import agenda_stub
from tests.test_agente_tools_2026_10_31 import AJ, SALUDO, Guion
from tests.test_rag_e2e import Dialog, all_text

PH = "tg_5550001122"
ENERO = {"event_active": "1", "event_date": "2099-01-13", "event_address": "Ciudad de México",
         "event_price_nonmember": "6000"}


def _dlg(monkeypatch, settings, lead=None):
    d = Dialog(monkeypatch, lead={"phone": PH, "whatsapp_name": "", "interest": "both", **(lead or {})},
               settings={**AJ, **settings})
    agenda_stub.Calendario(monkeypatch, d.lead, now=agenda_stub.NOW)
    g = Guion(monkeypatch, {})
    d._add("lead", "Hola")
    for b in SALUDO:
        d._add("anna", b)
    return d, g


def test_phrase_with_event():
    txt = guion_evento.ambos(ENERO)
    assert "de los dos" in txt and "13 de enero" in txt and "en CDMX," in txt
    assert "seleccione especialmente para ti" in txt and "perfil" not in txt.lower()


def test_phrase_city_not_full_address():
    """Полный адрес места во фразе-связке не нужен: CDMX, а вне CDMX — город по адресу."""
    assert "en CDMX," in guion_evento.ambos({**ENERO, "event_address": "Av. Masaryk 123, Polanco"})
    assert "en Cancún," in guion_evento.ambos({**ENERO, "event_address": "Zona Hotelera, Cancún"})


def test_phrase_without_event():
    txt = guion_evento.ambos({"event_active": "0"})
    assert "próxima fecha" in txt and "seleccione especialmente para ti" in txt


@pytest.mark.asyncio
async def test_both_button_no_event_card_but_service_questions(monkeypatch):
    d, g = _dlg(monkeypatch, ENERO)
    res = await d.say(kb.INTEREST_LABELS[2])
    msgs = all_text(res)
    assert msgs[0] == guion_evento.ambos({**AJ, **ENERO})
    assert servicio.ANKETA in msgs                              # вопросы подбора
    assert not any(guion_evento.CARD_Q in m for m in msgs)      # без карточки и «¿Quieres ir?»
    assert res.get("tg_keyboard") != "si" and not res.get("lista_espera")
    assert res["extracted"].get("interest") == "both"
    assert kb.asks_phone(msgs[-1])                              # номер, как на «Servicio personalizado»
    assert not g.contextos                                      # модель не звали


@pytest.mark.asyncio
async def test_both_button_without_event(monkeypatch):
    d, g = _dlg(monkeypatch, {"event_active": "0"})
    res = await d.say(kb.INTEREST_LABELS[2])
    msgs = all_text(res)
    assert "próxima fecha" in msgs[0] and servicio.ANKETA in msgs and not g.contextos
    assert res.get("lista_espera")                              # обещали «te aviso» — в «Следующий ивент»


@pytest.mark.asyncio
async def test_past_event_counts_as_no_event(monkeypatch):
    d, g = _dlg(monkeypatch, {**ENERO, "event_date": "2020-01-13"})
    res = await d.say(kb.INTEREST_LABELS[2])
    assert "próxima fecha" in all_text(res)[0] and res.get("lista_espera")


@pytest.mark.asyncio
async def test_second_press_does_not_repeat_phrase(monkeypatch):
    d, g = _dlg(monkeypatch, ENERO)
    d._add("lead", kb.INTEREST_LABELS[2])
    d._add("anna", guion_evento.ambos({**AJ, **ENERO}))
    d._add("anna", servicio.ANKETA)
    res = await d.say(kb.INTEREST_LABELS[2])
    assert (res.get("rag_meta") or {}).get("fuentes") != ["ambos_boton"]
    assert not any(m.startswith(guion_evento.AMBOS_INICIO) for m in all_text(res))


@pytest.mark.asyncio
async def test_booked_call_no_restart(monkeypatch):
    d, g = _dlg(monkeypatch, ENERO, {"is_single": True, "age": 36, "profession": "abogado", "photo_received": True,
                                     "videocall_event_id": "ev1"})
    res = await d.say(kb.INTEREST_LABELS[2])
    assert (res.get("rag_meta") or {}).get("fuentes") != ["ambos_boton"]


@pytest.mark.asyncio
async def test_no_second_emoji_in_a_row(monkeypatch):
    d, g = _dlg(monkeypatch, ENERO)                             # последний ответ бота — приветствие с 🤍
    msgs = all_text(await d.say(kb.INTEREST_LABELS[2]))
    assert kb.asks_phone(msgs[-1]) and "🤍" not in msgs[-1]


@pytest.mark.asyncio
async def test_both_button_data_known_asks_photos(monkeypatch):
    d, g = _dlg(monkeypatch, ENERO, {"is_single": True, "age": 36, "profession": "abogado",
                                     "extra_data": {"contact_phone": "+5215512345678"}})
    msgs = all_text(await d.say(kb.INTEREST_LABELS[2]))
    assert msgs[0].startswith("Perfecto, te cuento de los dos") and servicio.ANKETA not in msgs
    assert servicio.FOTOS in msgs


@pytest.mark.asyncio
async def test_event_button_still_shows_card(monkeypatch):
    d, g = _dlg(monkeypatch, ENERO, {"interest": "event"})
    res = await d.say(kb.INTEREST_LABELS[0])
    assert any(guion_evento.CARD_Q in m for m in all_text(res)) and res.get("tg_keyboard") == "si"


# ── подсказка к звонку в алертах (владелица 2026-12-10: «прописывать в алертах, что сказать на звонке») ──

from unittest.mock import AsyncMock  # noqa: E402

import escalation  # noqa: E402

BOTH = {"phone": "tg_5550001122", "name": "Juan", "interest": "both"}


def test_consejo_only_for_both():
    assert escalation.consejo_llamada(BOTH) == escalation.CONSEJO_AMBOS
    assert escalation.consejo_llamada({"interest": "agency"}) == "" and escalation.consejo_llamada(None) == ""


@pytest.mark.asyncio
async def test_call_ready_and_booked_alerts_have_hint(monkeypatch):
    send = AsyncMock(return_value=1)
    monkeypatch.setattr(escalation, "_send_business_alert", send)
    await escalation.notify_call_ready(BOTH, "ok", cuando="jueves 10:00")
    await escalation.notify_videocall_booked(BOTH, "jueves 10:00", "Аня")
    await escalation.notify_call_ready({**BOTH, "interest": "event"}, "ok", cuando="jueves 10:00")
    textos = [c.args[0] for c in send.await_args_list]
    assert "начни с подбора" in textos[0] and "начни с подбора" in textos[1]
    assert "начни с подбора" not in textos[2]


@pytest.mark.asyncio
async def test_confirm_alert_has_hint(monkeypatch):
    sent = []
    monkeypatch.setattr(escalation, "_confirm_recipients", AsyncMock(return_value=("1",)))

    async def fake(token, chat, text, kb=None):
        sent.append(text)
        return True
    monkeypatch.setattr(escalation, "_send_telegram", fake)
    await escalation.notify_call_confirm(BOTH, "confirmo")
    await escalation.notify_call_confirm(BOTH, "cancelar")
    assert "начни с подбора" in sent[0] and "начни с подбора" not in sent[1]


@pytest.mark.asyncio
async def test_confirm_analysis_admins_go_through_translation(monkeypatch):
    """Рите (EN в CRM) «подтвердил звонок», «разбор созвона» и сообщения админам — по-английски (раньше мимо перевода)."""
    seen, sent = [], []

    async def for_chat(chat_id, text, kb):
        seen.append(text)
        return "EN:" + text, kb

    async def fake(token, chat, text, kb=None):
        sent.append(text)
        return True
    monkeypatch.setattr(escalation, "_for_chat", for_chat)
    monkeypatch.setattr(escalation, "_send_telegram", fake)
    monkeypatch.setattr(escalation, "_confirm_recipients", AsyncMock(return_value=("7421556718",)))
    monkeypatch.setattr(escalation.settings, "tg_manager_admin_ids", "7421556718")
    await escalation.notify_call_confirm(BOTH, "confirmo")
    await escalation.notify_call_analysis(BOTH, "brief", "won")
    await escalation.notify_admins("Бот на паузе")
    assert len(sent) == 3 and all(t.startswith("EN:") for t in sent)


def test_translation_glossary_names_matchmaking():
    import traduccion
    assert "personalized matchmaking" in traduccion.SYSTEM and "ивент = event" in traduccion.SYSTEM


@pytest.mark.asyncio
async def test_event_call_no_matchmaking_hint(monkeypatch):
    send = AsyncMock(return_value=1)
    monkeypatch.setattr(escalation, "_send_business_alert", send)
    await escalation.notify_call_ready(BOTH, "ok", cuando="jueves 10:00", evento=True)
    assert "начни с подбора" not in send.await_args.args[0]
