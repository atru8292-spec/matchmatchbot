"""Запись лида агентства на звонок (решение владелицы 2026-10-26): бот сам предлагает конкретное
время, как Аня, и записывает через booking.resolve_and_book в Google Календарь.

Календарь и БД — заглушки (tests/agenda_stub.py), модель — заглушка Dialog: ни Google, ни OpenAI
не вызываются. «Сейчас» — понедельник 26 октября 2026, 9:00 по Мехико; окна по умолчанию
(в настройках теста их нет) — 7:00–14:00 у всех троих."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

import agenda
import ai_conversation as rag
import booking
import db
import escalation
import main
import servicio
from tests import agenda_stub
from tests.agenda_stub import NOW
from tests.test_agencia_anya_2026_10_24 import AGENCIA, lead_ready, pitched, started
from tests.test_rag_e2e import SETTINGS, Dialog, all_text

LUN_11 = NOW.replace(hour=11)
LUN_12 = NOW.replace(hour=12)
MAR = NOW + timedelta(days=1)


def at(day: datetime, h: int, m: int = 0) -> datetime:
    return day.replace(hour=h, minute=m, second=0, microsecond=0)


def booked_msg(dt):
    return booking.message_for(booking.Result(booking.Outcome.BOOKED, when=dt))


def vague_msg():
    return booking.message_for(booking.Result(booking.Outcome.VAGUE, hours_text="7am a 2pm"))


def invited(monkeypatch, settings=None, now=NOW, **lead):
    """Лид агентства прислал данные и фото, бот позвал на звонок (её INVITACION)."""
    d = pitched(started(Dialog(monkeypatch, lead={**lead_ready(), "name": "Luis", **lead},
                               settings=settings)))
    cal = agenda_stub.Calendario(monkeypatch, d.lead, now=now)
    return d, cal


# ───────────────────────── разбор времени ─────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("martes a las 10am", at(MAR, 10)),
    ("puedes mañana a las 2pm?", at(MAR, 14)),
    ("jueves a las 12pm", at(NOW + timedelta(days=3), 12)),
    ("el 28 a las 11", at(NOW + timedelta(days=2), 11)),
    ("28 de octubre 4:30pm", at(NOW + timedelta(days=2), 16, 30)),
    ("mañana a las 10 de la mañana", at(MAR, 10)),
    ("el lunes a las 8", at(NOW + timedelta(days=7), 8)),       # сегодня понедельник, 8:00 прошло
])
def test_interpretar_exacta(text, expected):
    assert agenda.interpretar(text, NOW) == ("exacta", expected)


@pytest.mark.parametrize("text", ["mañana en la tarde", "el viernes", "a las 10", "la próxima semana",
                                  "en la mañana"])
def test_interpretar_vaga(text):
    assert agenda.interpretar(text, NOW)[0] == "vaga"


def test_interpretar_otro_huso_a_cdmx():
    """Лид назвал свой пояс: 10am в Колумбии (UTC-5) = 9am в Мехико (UTC-6)."""
    assert agenda.interpretar("mañana a las 10am hora de Colombia", NOW) == ("exacta", at(MAR, 9))


def test_oferta_formato():
    assert agenda.oferta_texto(LUN_11) == \
        "Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?"
    assert agenda.ofrecido(agenda.oferta_texto(LUN_11), NOW) == LUN_11


# ───────────────────────── поиск свободного часа ─────────────────────────

@pytest.mark.asyncio
async def test_slot_from_crm_windows_not_text(monkeypatch):
    """Часы и пояса — из настроек мини-CRM: Аня до 16:00, сейчас 13:00 → 15:00 (у Милы и Риты
    окно уже закрыто), а не «7am a 2pm» по умолчанию."""
    crm = {**SETTINGS, "assignee_anya_tz": "America/Mexico_City", "assignee_anya_start": "07:00",
           "assignee_anya_end": "16:00", "assignee_mila_end": "14:00", "assignee_rita_end": "14:00"}
    d, cal = invited(monkeypatch, settings=crm, now=NOW.replace(hour=13))
    r = await d.say("sí")
    assert all_text(r) == [agenda.oferta_texto(NOW.replace(hour=15))]


@pytest.mark.asyncio
async def test_slot_not_before_two_hours_next_day(monkeypatch):
    """13:00, окна 7–14 у всех троих → сегодня свободного часа через 2 часа нет — завтра 7:00."""
    crm = {**SETTINGS, **{f"assignee_{s}_{k}": v for s in ("anya", "mila", "rita")
                          for k, v in (("tz", "America/Mexico_City"), ("start", "07:00"), ("end", "14:00"))}}
    d, cal = invited(monkeypatch, settings=crm, now=NOW.replace(hour=13))
    r = await d.say("ok")
    assert all_text(r) == [agenda.oferta_texto(at(MAR, 7))] and not r.get("agenda_alerta")


@pytest.mark.asyncio
async def test_no_windows_uses_anya_default_and_alerts(monkeypatch):
    """Окон в мини-CRM нет вообще — окна Ани по умолчанию 07:00–16:00 и алерт (решение 2026-10-26)."""
    d, cal = invited(monkeypatch, now=NOW.replace(hour=13))
    r = await d.say("ok")
    assert all_text(r) == [agenda.oferta_texto(NOW.replace(hour=15))]
    assert agenda.ALERTA_SIN_VENTANAS in r["agenda_alerta"]


# ───────────────────────── диалоги ─────────────────────────

@pytest.mark.asyncio
async def test_offer_and_accept_books(monkeypatch):
    d, cal = invited(monkeypatch)
    r = await d.say("sí")
    assert all_text(r) == [agenda.oferta_texto(LUN_11)] and d.model_calls == []
    r = await d.say("perfecto")
    assert all_text(r) == [booked_msg(LUN_11), servicio.NOMBRE_EMAIL]
    assert r["funnel_stage"] == "videocall_set" and r["agenda"]["paso"] == "booked"
    assert [w for _, w in cal.created] == [LUN_11] and cal.saved[0]["assignee"] == "Аня"
    assert d.model_calls == []


@pytest.mark.asyncio
async def test_lead_names_own_time(monkeypatch):
    d, cal = invited(monkeypatch)
    r = await d.say("sí, el martes a las 10am")
    assert all_text(r) == [booked_msg(at(MAR, 10)), servicio.NOMBRE_EMAIL]
    assert [w for _, w in cal.created] == [at(MAR, 10)]


@pytest.mark.asyncio
async def test_lead_names_other_time_after_offer(monkeypatch):
    """Предложили 11:00, лид: «mejor a las 12» — тот же день, 12:00."""
    d, cal = invited(monkeypatch)
    await d.say("va")
    r = await d.say("mejor a las 12")
    assert all_text(r)[0] == booked_msg(LUN_12) and [w for _, w in cal.created] == [LUN_12]


@pytest.mark.asyncio
async def test_busy_offers_other_then_books(monkeypatch):
    d, cal = invited(monkeypatch)
    cal.busy[at(MAR, 10)] = {"Аня", "Мила", "Рита"}
    r = await d.say("mañana a las 10am")
    alt = at(MAR, 10, 30)
    assert all_text(r) == [booking.message_for(booking.Result(booking.Outcome.BUSY, alt_when=alt))]
    assert cal.created == []
    r = await d.say("sí")
    assert all_text(r) == [booked_msg(alt), servicio.NOMBRE_EMAIL]


@pytest.mark.asyncio
async def test_out_of_hours_then_valid_time(monkeypatch):
    d, cal = invited(monkeypatch)
    r = await d.say("sí, mañana a las 6pm")
    assert all_text(r) == [booking.message_for(booking.Result(booking.Outcome.OUT_OF_HOURS,
                                                              hours_text="7am a 2pm"))]
    assert cal.created == []
    r = await d.say("mañana a las 12pm")
    assert all_text(r)[0] == booked_msg(at(MAR, 12))


@pytest.mark.asyncio
async def test_past_time(monkeypatch):
    d, cal = invited(monkeypatch)
    r = await d.say("hoy a las 8am")
    assert all_text(r) == [booking.message_for(booking.Result(booking.Outcome.PAST))]
    assert cal.created == []


@pytest.mark.asyncio
async def test_vague_time_offers_slot_in_range(monkeypatch):
    """«sí, mañana en la tarde» — конкретный слот завтра после обеда, а не вопрос (решение 2026-10-26)."""
    d, cal = invited(monkeypatch)
    r = await d.say("sí, mañana en la tarde")
    assert all_text(r) == [agenda.oferta_texto(at(MAR, 12))] and cal.created == []
    r = await d.say("a las 11am del martes")
    assert all_text(r)[0] == booked_msg(at(MAR, 11))


@pytest.mark.asyncio
async def test_two_refusals_then_ask_time(monkeypatch):
    d, cal = invited(monkeypatch)
    r = await d.say("sí")
    assert all_text(r) == [agenda.oferta_texto(LUN_11)]
    r = await d.say("no puedo")
    assert all_text(r) == [agenda.oferta_texto(LUN_12)]
    r = await d.say("mejor otro día")
    assert all_text(r) == [vague_msg()], "после второго отказа — его время, третьего предложения нет"
    assert cal.created == []


@pytest.mark.asyncio
async def test_refusal_otro_dia_offers_next_day(monkeypatch):
    d, cal = invited(monkeypatch)
    await d.say("sí")
    r = await d.say("mejor otro día")
    assert all_text(r) == [agenda.oferta_texto(at(MAR, 7))]


@pytest.mark.asyncio
async def test_google_failure_error_text_and_flag(monkeypatch):
    """Календарь не прочитался при подборе — слот по окнам и алерт (не молчим и не откладываем,
    решение 2026-10-26); сбой при самой записи — как раньше «Déjame confirmar…» и ручной режим."""
    d, cal = invited(monkeypatch)
    cal.error = True
    r = await d.say("sí")
    assert all_text(r) == [agenda.oferta_texto(LUN_11)] and not r.get("agenda_error")
    assert agenda.ALERTA_CALENDARIO in r["agenda_alerta"]
    r2_d, cal2 = invited(monkeypatch)
    cal2.error = True
    r2 = await r2_d.say("sí, mañana a las 10am")
    assert all_text(r2) == [agenda.ERROR_LEAD] and r2["agenda_error"] is True


@pytest.mark.asyncio
async def test_google_not_configured_error(monkeypatch):
    d = pitched(started(Dialog(monkeypatch, lead=lead_ready())))
    agenda_stub.Calendario(monkeypatch, d.lead, configured=False)
    r = await d.say("sí")
    assert all_text(r) == [agenda.oferta_texto(LUN_11)] and agenda.ALERTA_CALENDARIO in r["agenda_alerta"]


@pytest.mark.asyncio
async def test_main_google_error_manual_and_alert(monkeypatch):
    send = AsyncMock(return_value=1); monkeypatch.setattr(main.sender, "send", send)
    upd = AsyncMock(); monkeypatch.setattr(db, "update_lead_fields", upd)
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock())
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"mode": "auto"}))
    monkeypatch.setattr(db, "reset_followup_timer", AsyncMock())
    esc = AsyncMock(); monkeypatch.setattr(escalation, "notify_escalation", esc)
    result = rag._result([agenda.ERROR_LEAD], agenda_error=True, rag_meta={"fuentes": ["agenda"]})
    await main._apply_ai_result("wa_5215512345678", {"phone": "wa_5215512345678", "mode": "auto"},
                                "sí", result)
    send.assert_awaited_once()
    assert send.call_args.args[1] == [agenda.ERROR_LEAD]
    upd.assert_any_await("wa_5215512345678", mode="manual")
    assert esc.call_args.args[1] == "Google не записал, назначь время сама"


@pytest.mark.asyncio
async def test_reschedule_after_booking(monkeypatch):
    d, cal = invited(monkeypatch)
    await d.say("sí")
    await d.say("sí")
    assert [w for _, w in cal.created] == [LUN_11]
    r = await d.say("mejor otro día")
    assert all_text(r) == [agenda.oferta_texto(at(MAR, 7))]
    r = await d.say("ok")
    # почты ещё нет — без «Te paso el link actualizado…» (про ссылку — после почты, 2026-10-28)
    resched = booking.message_for(booking.Result(booking.Outcome.RESCHEDULED, when=at(MAR, 7)), con_link=False)
    assert all_text(r)[0] == resched
    assert len(cal.created) == 1 and cal.patched == [("ev1", at(MAR, 7))], "перенос, не второе событие"


@pytest.mark.asyncio
async def test_reschedule_with_explicit_time(monkeypatch):
    d, cal = invited(monkeypatch)
    await d.say("sí, mañana a las 10am")
    r = await d.say("perdón, mejor el miércoles a las 9am")
    assert all_text(r)[0] == booking.message_for(
        booking.Result(booking.Outcome.RESCHEDULED, when=at(NOW + timedelta(days=2), 9)), con_link=False)
    assert len(cal.created) == 1 and len(cal.patched) == 1


@pytest.mark.asyncio
async def test_repeat_ok_after_booking_no_second_event(monkeypatch):
    d, cal = invited(monkeypatch)
    await d.say("sí")
    await d.say("sí")
    r = await d.say("ok")
    texts = all_text(r)
    assert len(cal.created) == 1 and cal.patched == []
    assert vague_msg() not in texts and not any("Estas disponible" in t for t in texts)


@pytest.mark.asyncio
async def test_name_email_after_booking(monkeypatch):
    d, cal = invited(monkeypatch)
    await d.say("sí")
    await d.say("sí")
    r = await d.say("Luis Pérez García, luis@gmail.com")
    assert r["messages"] == [servicio.GRACIAS] and r["llamada_lista"] is True
    assert r["llamada_datos"] == {"nombre": "Luis Pérez García", "email": "luis@gmail.com"}
    assert r["funnel_stage"] == "videocall_set"


@pytest.mark.asyncio
async def test_main_booked_alert_with_date(monkeypatch):
    """Имя и почта после записи: «Muchas gracias!», ручной режим, алерт Ане и Арине с датой."""
    send = AsyncMock(return_value=1); monkeypatch.setattr(main.sender, "send", send)
    upd = AsyncMock(); monkeypatch.setattr(db, "update_lead_fields", upd)
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock())
    tg = AsyncMock(); monkeypatch.setattr(escalation, "_send_business_alert", tg)
    lead = {"phone": "wa_5215512345678", "videocall_at": at(MAR, 10), "videocall_event_id": "ev1"}
    result = rag._result([servicio.GRACIAS], llamada_lista=True,
                         llamada_datos={"nombre": "Luis Pérez", "email": "l@x.com"},
                         funnel_stage="videocall_set", rag_meta={})
    await main._apply_ai_result(lead["phone"], lead, "Luis Pérez, l@x.com", result)
    upd.assert_any_await(lead["phone"], mode="manual")
    assert send.call_args.args[1] == [servicio.GRACIAS]
    text = tg.call_args.args[0]
    assert text.startswith("📞 Лид записан на martes 27 de octubre a las 10:00 AM (hora de CDMX). "
                           "Отправь ему ссылку на звонок")
    assert "Luis Pérez" in text and "l@x.com" in text and "+5215512345678" in text
    assert tg.call_args.kwargs.get("also_dev") is True


# ───────────────────────── что не меняется ─────────────────────────

@pytest.mark.asyncio
async def test_event_branch_untouched(monkeypatch):
    """Ивент: шаг записи не заходит (agencia=False)."""
    mem = {"ultimo_mensaje_anna": servicio.INVITACION, "prior": []}
    assert await agenda.paso({"interest": "event"}, mem, "sí", agencia=False) is None


@pytest.mark.asyncio
async def test_name_step_not_hijacked(monkeypatch):
    """«mejor llámame tú» на её «cual es tu nombre…» без записи — как раньше, Ане."""
    d = started(Dialog(monkeypatch, lead=AGENCIA))
    agenda_stub.Calendario(monkeypatch, d.lead)
    d._add("anna", servicio.NOMBRE_EMAIL)
    r = await d.say("mejor llámame tú")
    assert r["action"] == "silent"


# ───────────────────────── по ревью ─────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("mañana a las 3 y media", at(MAR, 15, 30)),
    ("Soy Santiago, mañana a las 10", at(MAR, 10)),        # имя, не Чили
    ("mañana a las 10 hora central", at(MAR, 10)),          # так говорят и в Мехико
])
def test_interpretar_por_revision(text, expected):
    assert agenda.interpretar(text, NOW) == ("exacta", expected)


@pytest.mark.asyncio
async def test_refusal_of_offered_hour_not_booked(monkeypatch):
    """Предложили 11:00, «no puedo a las 11» — отказ, не запись на 11:00."""
    d, cal = invited(monkeypatch)
    await d.say("sí")
    r = await d.say("no puedo a las 11")
    assert cal.created == [] and all_text(r) == [agenda.oferta_texto(LUN_12)]


@pytest.mark.asyncio
async def test_refusal_with_other_day_offers_that_day(monkeypatch):
    d, cal = invited(monkeypatch)
    await d.say("sí")
    r = await d.say("hoy no puedo, mejor el miércoles")
    assert all_text(r) == [agenda.oferta_texto(at(NOW + timedelta(days=2), 7))]


@pytest.mark.asyncio
async def test_stale_offer_not_booked_next_year(monkeypatch):
    """Ответ на предложение пришёл, когда час уже прошёл: новое предложение, не запись через год."""
    d, cal = invited(monkeypatch, now=NOW.replace(hour=15))
    d._add("anna", agenda.oferta_texto(LUN_11))
    r = await d.say("sí")
    assert cal.created == [] and all_text(r) == [agenda.oferta_texto(at(MAR, 7))]


@pytest.mark.asyncio
async def test_no_email_after_booking_not_reschedule(monkeypatch):
    d, cal = invited(monkeypatch)
    await d.say("sí")
    await d.say("sí")
    r = await d.say("no tengo email")
    assert cal.patched == [] and not any("Estas disponible" in t for t in all_text(r))


@pytest.mark.asyncio
async def test_same_time_twice_confirmation_not_dropped(monkeypatch):
    """Лид повторил то же время после записи — SAME, подтверждение уходит (не вырезается как повтор),
    имя и почту второй раз не просим."""
    d, cal = invited(monkeypatch)
    await d.say("sí, mañana a las 10am")
    r = await d.say("entonces mañana a las 10am")
    assert all_text(r) == [booking.message_for(booking.Result(booking.Outcome.SAME, when=at(MAR, 10)))]
    assert len(cal.created) == 1 and cal.patched == []


@pytest.mark.asyncio
async def test_main_booked_but_lead_went_manual_alerts(monkeypatch):
    send = AsyncMock(return_value=1); monkeypatch.setattr(main.sender, "send", send)
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"mode": "manual"}))
    esc = AsyncMock(); monkeypatch.setattr(escalation, "notify_escalation", esc)
    result = rag._result([booked_msg(LUN_11)], agenda={"paso": "booked", "when": LUN_11.isoformat()},
                         funnel_stage="videocall_set", rag_meta={"fuentes": ["agenda"]})
    await main._apply_ai_result("wa_5215512345678", {"phone": "wa_5215512345678", "mode": "auto"}, "sí", result)
    send.assert_not_awaited()
    assert "Бот записал лида на звонок (lunes 26 de octubre a las 11:00 AM" in esc.call_args.args[1]
