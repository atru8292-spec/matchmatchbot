"""Словарь textos_en/escalation.py: каждый бизнес-алерт из escalation.py (текст и кнопки) по-английски целиком,
без кириллицы. Без ИИ и без сети: Telegram подменен, перевод выключен — ловим русский текст, переводим словарем.

Два прогона: только наш словарь и все части вместе (motivos, digest, manager_bot — если уже есть), чтобы чужие
регулярки на короткие слова не ломали наши фразы.
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

import escalation
import funnel
import textos_en
from config import settings

WA = "wa_5215512345678"
TG = "tg_555000111"

LEAD_WA = {"phone": WA, "whatsapp_name": "José Luis Hernández", "funnel_stage": "qualified", "age": 41,
           "profession": "abogado", "city": "CDMX", "interest": "both",
           "extra_data": {"videocall_assignee": "Рита"}}
LEAD_TG = {"phone": TG, "name": "Andrés Martínez", "funnel_stage": "videocall_set",
           "extra_data": {"tg_username": "andres_mx", "contact_phone": "+52 55 1111 2222", "videocall_assignee": "Аня"}}
LEAD_SIN_NOMBRE = {"phone": WA, "funnel_stage": "new"}
LEADS = [LEAD_WA, LEAD_TG, LEAD_SIN_NOMBRE]
CALL_AT = datetime(2026, 12, 12, 17, 30, tzinfo=timezone.utc)
MSG = "Hola, ¿cuánto cuesta el servicio? Tengo 41 años"


@pytest.fixture(params=["solo", "todos"])
def dic(request, monkeypatch):
    """«solo» — только textos_en/escalation.py; «todos» — все части словаря, как в проде."""
    if request.param == "solo":
        monkeypatch.setattr(textos_en, "PARTES", ("escalation",))
    monkeypatch.setattr(textos_en, "_cache", None)
    return request.param


@pytest.fixture
def sent(monkeypatch, dic):
    """Ловим (текст, кнопки) всех отправок ботом «Лиды». Перевод в отправке выключен: ловим русский оригинал."""
    monkeypatch.setattr(settings, "tg_manager_bot_token", "x")
    monkeypatch.setattr(settings, "tg_manager_chat_id", "111")
    monkeypatch.setattr(settings, "tg_alerts_chat_id", "")
    monkeypatch.setattr(escalation, "_SILENT_SENT", {})
    monkeypatch.setattr(escalation, "_ENGLISH_SENT", {})

    async def same(chat_id, text, markup):
        return text, markup
    monkeypatch.setattr(escalation, "_for_chat", same)
    calls = []

    async def fake_send(token, chat_id, text, reply_markup=None):
        calls.append((text, reply_markup))
        return True
    monkeypatch.setattr(escalation, "_send_telegram", AsyncMock(side_effect=fake_send))
    return calls


def _labels(markup):
    return [b.get("text", "") for row in (markup or {}).get("inline_keyboard") or [] for b in row]


def _check(calls):
    """Все пойманные алерты: перевод без кириллицы в тексте и в кнопках."""
    assert calls, "алерт не ушел"
    for text, markup in calls:
        en = textos_en.traducir(text)
        assert textos_en.faltan(en) == [], f"осталось по-русски:\n{en}"
        for label in _labels(markup):
            en_label = textos_en.traducir(label)
            assert not textos_en.CIRILICA.search(en_label), f"кнопка по-русски: {en_label!r}"


async def _all_business_alerts():
    """Вызвать каждую бизнес-функцию escalation.py со всеми ветками."""
    for lead in LEADS:
        for stage in funnel.FUNNEL_STAGES:
            await escalation.notify_escalation({**lead, "funnel_stage": stage}, "Precio del servicio", MSG)
        await escalation.notify_escalation(lead, "", MSG)
        escalation._SILENT_SENT.clear()
        await escalation.notify_bot_silent(lead, MSG, "sin datos verificados", detail="precio en USD")
        await escalation.notify_bot_silent({**lead, "phone": ""}, MSG, "otra causa")
        await escalation.notify_vip(lead)
        await escalation.notify_low_income(lead, MSG, "mesero")
        for idioma in ("английский", "немецкий", "португальский", "французский", "итальянский"):
            escalation._ENGLISH_SENT.clear()
            await escalation.notify_english_lead(lead, "Hello, how much is it?", idioma)
        for reason in ("no_tab", "no_slot", "bad_layout", "no_setting", "no_data", "error"):
            await escalation.notify_guest_list_issue(lead, "Diciembre 12", reason)
        await escalation.notify_block(lead, "escort")
        await escalation.notify_photo_review(lead, "foto borrosa, no se ve la cara")
        await escalation.notify_manual_inbound(lead, "¿Sigue en pie la llamada?")
        await escalation.notify_payment(lead)
        await escalation.notify_payment(lead, posible=True, detalle="comprobante.jpg")
        await escalation.notify_partial_answer(lead, MSG, ["¿Tienen oficina en Monterrey?", "¿Aceptan tarjeta?"])
        await escalation.notify_guest_paid(lead, "¿A qué hora empieza?")
        await escalation.notify_reembolso(lead, "Quiero mi reembolso")
        await escalation.notify_red_social(lead, "@jose.luis.h")
        await escalation.notify_red_social(lead, "https://instagram.com/jose", horas=5)
        await escalation.notify_red_social(lead, "facebook: José", espera=False)
        await escalation.notify_separado(lead, "separado")
        await escalation.notify_separado(lead, "divorciado")
        await escalation.notify_muchas_sin_respuesta(lead, MSG, 3)
        await escalation.notify_tercero(lead, "Soy su asistente, le escribo de parte del Lic. Pérez")
        await escalation.notify_feedback(lead, "Me encantó el evento", encuesta=False)
        await escalation.notify_feedback(lead, "¿Cuándo es el próximo?", encuesta=True)
        await escalation.notify_agenda_alerta(lead, "Revisar horario manualmente", "martes 16 a las 10:00")
        await escalation.notify_agenda_alerta(lead, "Revisar horario manualmente")
        for evento in (False, True):
            await escalation.notify_call_ready(lead, MSG, nombre="José Luis", email="jl@mail.com",
                                               cuando="martes 16 de diciembre, 10:00", evento=evento,
                                               asignado="Рита", meet="https://meet.google.com/abc-defg-hij")
            await escalation.notify_call_ready(lead, MSG, cuando="martes 16 de diciembre, 10:00", evento=evento)
            await escalation.notify_call_ready(lead, MSG, cuando="martes 16 de diciembre, 10:00", evento=evento,
                                               asignado="Аня")
            await escalation.notify_call_ready(lead, MSG, evento=evento)
        for ok in (True, False):
            await escalation.notify_call_request(lead, "Mejor llámame", manual_ok=ok)
            await escalation.notify_companion_question(lead, "¿Puedo ir con un amigo?", manual_ok=ok)
        await escalation.notify_optout(lead)
        for assignee in ("Аня", "Рита", "Мила", None):
            await escalation.notify_videocall_booked(lead, "jueves 18 de diciembre, 12:00", assignee)
        for accion in ("confirmo", "cambiar", "cancelar", "sin_respuesta"):
            await escalation.notify_call_confirm(lead, accion, CALL_AT)
            await escalation.notify_call_confirm(lead, accion, CALL_AT, manual=True)
        await escalation.notify_call_confirm(lead, "cancelar", CALL_AT, calendario_ok=False)
        await escalation.notify_call_confirm(lead, "confirmo", None)
        await escalation.notify_call_analysis(lead, "Interesado, pide pagar en dos partes", "comprará")
        await escalation.notify_calendar_change(lead, None)
        await escalation.notify_calendar_change(lead, CALL_AT)
        await escalation.notify_placeholder(lead["phone"], ["Te espero el [event_date] en [event_address]"])
    await escalation.notify_feedback_digest(
        [{"nombre": "Carlos", "texto": "Muy bien organizado", "phone": WA, "gracias": True},
         {"nombre": None, "texto": "Faltó música", "phone": TG}]
        + [{"nombre": f"Invitado {i}", "texto": "ok", "phone": f"wa_52155000{i:04d}"} for i in range(31)])
    invitados = [{"nombre": "Carlos Ruiz", "phone": WA}, {"nombre": None, "phone": TG}]
    await escalation.notify_encuesta_lista("2026-12-12", invitados)
    await escalation.notify_encuesta_lista("2026-12-31", invitados)
    await escalation.notify_encuesta_lista("pronto", invitados)
    # кнопки, которые строятся отдельно (карточка лида в менеджер-боте)
    return [(f"·{n}", kb) for n, kb in (
        ("card_bot", escalation.card_action_kb(WA, False)),
        ("card_manual", escalation.card_action_kb(WA, True)),
        ("pay_target", escalation.payment_target_kb(WA)),
        ("photo", escalation.photo_action_kb(WA)),
        ("block", escalation.block_action_kb(WA)),
        ("video", escalation.videocall_action_kb(WA)),
    )]


async def test_every_business_alert_fully_english(sent):
    extra = await _all_business_alerts()
    _check(sent + extra)


async def test_crm_and_tg_hints_translated(sent):
    await escalation.notify_vip(LEAD_TG)
    text, kb = sent[-1]
    en = textos_en.traducir(text)
    assert "in the mini CRM (lead from the Telegram bot)" in en
    assert "directly: t.me/andres_mx (first tap «Reply myself»)" in en
    assert "phone: +52 55 1111 2222" in en
    assert "🗂 In CRM: https://" in en
    assert [textos_en.traducir(x) for x in _labels(kb)] == ["✋ Reply myself", "📇 Lead card"]


async def test_call_ready_reads_naturally(sent):
    await escalation.notify_call_ready(LEAD_WA, MSG, nombre="José Luis", cuando="martes 16 de diciembre, 10:00",
                                       evento=True, asignado="Рита")
    en = textos_en.traducir(sent[-1][0])
    assert en.startswith("📞 Event: lead booked for a call on martes 16 de diciembre, 10:00 "
                         "(30 min in the calendar, with Rita). Send him the call link\nName: José Luis\n"
                         "Email: not given\nNumber: +5215512345678\n")
    await escalation.notify_call_ready(LEAD_WA, MSG, cuando="martes 16 de diciembre, 10:00")
    en = textos_en.traducir(sent[-1][0])
    assert en.startswith("📞 Lead booked for martes 16 de diciembre, 10:00. Send him the call link\n")
    assert "💡 Interested in both the event and personalized matchmaking." in en


async def test_numbers_dates_and_names(sent):
    await escalation.notify_encuesta_lista("2026-12-12", [{"nombre": None, "phone": TG}])
    en = textos_en.traducir(sent[-1][0])
    assert en.startswith("📋 Post-event survey for December 12: goes out December 13 at 12:00 (Mexico City) "
                         "to these guests (1).")
    assert "\n1. guest" in en
    await escalation.notify_red_social(LEAD_WA, "@jose", horas=5)
    assert textos_en.traducir(sent[-1][0]).startswith(
        "⏰ Waiting for approval for 5 h. Sent a social profile instead of a photo: @jose\n")
    await escalation.notify_videocall_booked(LEAD_SIN_NOMBRE, "jueves 18", "Мила")
    en = textos_en.traducir(sent[-1][0])
    assert "\nlead\n" in en and "👤 Handled by: Mila" in en
    await escalation.notify_muchas_sin_respuesta(LEAD_WA, MSG, 4)
    assert textos_en.traducir(sent[-1][0]).startswith("🙋 4 questions in a row with no answer, step in")


def test_own_word_rules_leave_other_texts_alone(dic):
    """Наши правила на «лид» и имена — только по контексту: чужие фразы с этими словами не трогаем."""
    if dic != "solo":
        pytest.skip("проверка только нашего словаря")
    for texto in ("новый лид пишет", "Рита, доброе утро!", "Аня звонит лиду"):
        assert textos_en.traducir(texto) == texto
