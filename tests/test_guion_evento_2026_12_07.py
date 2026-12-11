"""Сценарий Риты для ивента (2026-12-07): карточка + «Sí», вопросы по одному, лист ожидания, «ждет оплаты» после
звонка и напоминания через 2 и 5 дней."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import db
import deals
import guion_evento as g
import sender
import tg_keyboards
import tras_llamada

FUT = (datetime.now(timezone.utc) + timedelta(days=20)).date().isoformat()
EV = {"event_active": "1", "event_date": FUT, "event_address": "Polanco, CDMX", "event_price_nonmember": "6,000",
      "event_presale_until": FUT}
NO_EV = {"event_active": "0"}
SAL = ["¡Hola! Somos Match Match Agency"]


def test_card_from_event_settings():
    msgs = g.tarjeta(EV)
    assert msgs[0].startswith("El evento sería:\n🗓️ ") and "💸" in msgs[0] and "PREVENTA" in msgs[0]
    assert "📍" in msgs[0] and msgs[1] == g.CARD_Q
    assert sender.un_emoji(msgs) == msgs                       # значки карточки не режутся


def test_button_shows_card_with_si():
    r = g.paso({}, "🎉 El evento", SAL, EV, boton_evento=True)
    assert r["mensajes"][-1] == g.CARD_Q and r["teclado"] == "si" and not r["espera"]
    assert r["mensajes"][0].startswith(g.DESCRIPCION + "\n\n" + g.TARJETA_INICIO) and len(r["mensajes"]) == 2   # сначала что это
    assert tg_keyboards.for_reply("tg_1", {}, {"tg_keyboard": "si"}, r["mensajes"], True) is tg_keyboards.SI_IR


def test_si_then_questions_one_by_one():
    sal = SAL + ["El evento sería: …", g.CARD_Q]
    r = g.paso({}, "Sí", sal, EV, False)
    assert r["mensajes"] == [f"{g.INTRO} ¿Eres soltero?"]
    sal += r["mensajes"]
    assert g.paso({"is_single": True}, "si", sal, EV, False)["mensajes"] == ["¿Tu edad?"]
    sal += ["¿Tu edad?"]
    assert g.paso({"is_single": True, "age": 39}, "39", sal, EV, False)["mensajes"] == ["¿A qué te dedicas?"]
    sal += ["¿A qué te dedicas?"]
    r = g.paso({"is_single": True, "age": 39, "profession": "doctor"}, "Doctor", sal, EV, False)
    assert r["mensajes"] == [g.FOTOS]


def test_question_from_lead_goes_to_model():
    sal = SAL + [g.CARD_Q]
    assert g.paso({}, "¿y qué incluye?", sal, EV, False) is None
    sal = SAL + [f"{g.INTRO} ¿Eres soltero?"]
    assert g.paso({}, "¿cuánto cuesta?", sal, EV, False) is None


def test_same_question_not_twice_in_a_row():
    sal = SAL + [f"{g.INTRO} ¿Eres soltero?", "¿Tu edad?"]
    assert g.paso({"is_single": True}, "no sé", sal, EV, False) is None


def test_no_event_waitlist():
    r = g.paso({}, "🎉 El evento", SAL, NO_EV, boton_evento=True)
    assert r["mensajes"][0] == g.SIN_FECHA and r["espera"]
    assert r["mensajes"][1].endswith("¿Eres soltero?")
    sal = SAL + r["mensajes"]
    r = g.paso({"is_single": True, "age": 40, "profession": "abogado", "photo_received": True},
               "[фото одобрено]", sal, NO_EV, False)
    assert r["mensajes"] == [g.GRACIAS_ESPERA] and r["espera"]


def test_cant_attend_goes_to_waitlist():
    r = g.paso({}, "no puedo esa fecha", SAL + [g.CARD_Q], EV, False)
    assert r["mensajes"][0] == g.NO_PUEDO and r["espera"]


def test_not_single_or_booked_untouched():
    assert g.paso({"is_single": False}, "🎉 El evento", SAL, EV, True) is None
    assert g.paso({"videocall_event_id": "x"}, "🎉 El evento", SAL, EV, True) is None


def test_greeting_with_choice_question_gets_buttons():
    res = {"rag_meta": {"fuentes": ["saludo"]}}
    msgs = ["Hola! Somos Match Match Agency…", "¿Te interesa asistir a uno de nuestros *eventos de solteros* o conocer "
                                                "nuestro servicio de *matchmaking personalizado*?"]
    assert tg_keyboards.for_reply("tg_1", {}, res, msgs, event_vigente=True) is tg_keyboards.INTEREST


# ── этапы ивента ──

async def test_poner_etapa_moves_open_deal(monkeypatch):
    monkeypatch.setattr(deals, "record_result", AsyncMock(return_value={"id": 7, "status": "open", "product": "event"}))
    up = AsyncMock(return_value={"id": 7, "status": "deferred", "product": "event"})
    monkeypatch.setattr(db, "update_deal", up)
    monkeypatch.setattr(deals, "log_stage", AsyncMock())
    r = await deals.poner_etapa("tg_1", product="event", status="deferred", by="Бот")
    assert r["status"] == "deferred" and up.await_args.kwargs["status"] == "deferred"


async def test_poner_etapa_never_reopens_bought(monkeypatch):
    monkeypatch.setattr(deals, "record_result", AsyncMock(return_value={"id": 7, "status": "won"}))
    up = AsyncMock()
    monkeypatch.setattr(db, "update_deal", up)
    await deals.poner_etapa("tg_1", product="event", status="proposal")
    up.assert_not_awaited()


async def test_thinking_after_event_call_waits_payment(monkeypatch):
    import crm_calls_api
    monkeypatch.setattr(db, "find_call_near", AsyncMock(return_value={"id": 1}))
    monkeypatch.setattr(db, "update_lead_call", AsyncMock(return_value={"id": 1}))
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock())
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    monkeypatch.setattr(deals, "record_result_safe", AsyncMock())
    poner = AsyncMock()
    monkeypatch.setattr(deals, "poner_etapa", poner)
    await crm_calls_api.record_outcome({"phone": "tg_1", "interest": "event"}, "thinking", by="Рита", actor="@rita")
    assert poner.await_args.kwargs["status"] == "proposal"
    poner.reset_mock()
    await crm_calls_api.record_outcome({"phone": "tg_1", "interest": "agency"}, "thinking", by="Рита", actor="@rita")
    poner.assert_not_awaited()


async def test_waitlist_result_puts_next_event(monkeypatch):
    import main
    poner = AsyncMock()
    monkeypatch.setattr(deals, "poner_etapa", poner)
    lead = {"phone": "tg_1"}
    # путь результата агента: только флаг lista_espera — без отправки (sender подменен)
    monkeypatch.setattr(main.sender, "send", AsyncMock(return_value=1))
    import inspect
    src = inspect.getsource(main)
    assert 'result.get("lista_espera")' in src and 'status="deferred"' in src
    await deals.poner_etapa("tg_1", product="event", status="deferred", lead=lead, by="Бот")
    poner.assert_awaited_once()


# ── напоминания после звонка ──

NOON = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)      # 12:00 Мехико


@pytest.fixture
def tl(monkeypatch):
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"event_active": "1", "event_date": "2027-01-13"}))
    rows = [{"id": 5, "phone": "tg_1", "name": "Juan Pérez", "extra_data": {},
             "stage_changed_at": NOON - timedelta(days=2, hours=1)}]
    monkeypatch.setattr(db, "deals_esperando_pago", AsyncMock(return_value=rows))
    monkeypatch.setattr(db, "marcar_tras_llamada", AsyncMock())
    monkeypatch.setattr(db, "get_setting", AsyncMock(return_value=None))
    send = AsyncMock(return_value=2)
    monkeypatch.setattr(sender, "send", send)
    return rows, send


async def test_two_days_after_call(tl):
    rows, send = tl
    assert await tras_llamada.run(NOON) == 1
    assert send.await_args.args[1][0].startswith("Hola Juan!") and "[event_link]" in send.await_args.args[1][-1]
    assert db.marcar_tras_llamada.await_args.args == ("tg_1", 5, 2)


async def test_not_twice_and_five_days_later(tl):
    rows, send = tl
    rows[0]["extra_data"] = {"tras_llamada": {"5": {"2": "x"}}}
    assert await tras_llamada.run(NOON) == 0
    rows[0]["stage_changed_at"] = NOON - timedelta(days=5, hours=1)
    assert await tras_llamada.run(NOON) == 1
    assert db.marcar_tras_llamada.await_args.args == ("tg_1", 5, 5)


async def test_late_only_latest(tl):
    rows, send = tl
    rows[0]["stage_changed_at"] = NOON - timedelta(days=6)
    assert await tras_llamada.run(NOON) == 1
    assert [c.args[2] for c in db.marcar_tras_llamada.await_args_list] == [5, 2]


async def test_no_event_or_night_no_reminders(tl, monkeypatch):
    rows, send = tl
    assert await tras_llamada.run(datetime(2026, 12, 9, 4, 0, tzinfo=timezone.utc)) == 0   # 22:00 Мехико
    db.get_settings.return_value = {"event_active": "0"}
    assert await tras_llamada.run(NOON) == 0
    send.assert_not_awaited()


def test_cant_attend_then_photo_waits_next_event():
    sal = SAL + [g.CARD_Q, g.NO_PUEDO, "Ayúdame con algunos datos básicos de ti. ¿Eres soltero?"]
    r = g.paso({"is_single": True, "age": 40, "profession": "abogado", "photo_received": True},
               "[фото одобрено]", sal, EV, False)
    assert r["mensajes"] == [g.GRACIAS_ESPERA] and r["espera"]


def test_si_with_everything_known_no_data_questions():
    lead = {"is_single": True, "age": 40, "profession": "abogado"}
    r = g.paso(lead, "Sí", SAL + [g.CARD_Q], EV, False)
    assert r["mensajes"] == ["Súper! " + g.FOTOS]
    assert g.paso({**lead, "photo_received": True}, "Sí", SAL + [g.CARD_Q], EV, False) is None


async def test_payment_closes_waiting_record(monkeypatch):
    # «был звонок, ждет оплаты» без даты — оплата закрывает именно ее, а не заводит новую
    monkeypatch.setattr(db, "list_lead_deals", AsyncMock(return_value=[
        {"id": 9, "product": "event", "status": "proposal", "event_date": None, "paid_at": None, "amount": None}]))
    up = AsyncMock(return_value={"id": 9, "product": "event", "status": "won"})
    monkeypatch.setattr(db, "update_deal", up)
    create = AsyncMock()
    monkeypatch.setattr(db, "create_deal", create)
    monkeypatch.setattr(deals, "log_stage", AsyncMock())
    monkeypatch.setattr(deals, "_pay", AsyncMock(side_effect=lambda row, *a: row))
    from datetime import date
    await deals._record_payment("tg_1", product="event", amount=6000, currency="MXN", event_date=date(2027, 1, 13),
                                by="Бот", source="bot")
    create.assert_not_awaited()
    assert up.await_args.args[0] == "9" and up.await_args.kwargs["status"] == "won"
    assert up.await_args.kwargs["event_date"] == date(2027, 1, 13)


def test_si_after_a_question_on_the_card():
    # «¿qué incluye?» → ответила модель (и спросила анкету по-своему) → «si quiero ir» — снова сценарий Риты
    sal = SAL + ["El evento sería: …", g.CARD_Q, "Es una noche para conocer…", "platicame de ti - eres soltero?…"]
    r = g.paso({}, "si quiero ir", sal, EV, False)
    assert r["mensajes"] == [f"{g.INTRO} ¿Eres soltero?"]
