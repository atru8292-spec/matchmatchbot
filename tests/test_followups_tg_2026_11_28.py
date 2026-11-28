"""Авто-рассылки для Telegram (владелица 2026-11-28: «надо да и хорошо их прописать»): догон по данным, фото и
звонку; окно 10–20 по Мехико; её догон агентства и ответ на него в режиме agent; напоминания без пустого времени."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

import db
import funnel
import scheduler
import sender
import servicio
from scripts import patch_reminders_2026_11_28 as pr
from tests.test_agente_tools_2026_10_31 import dialogo, fin
from tests.test_rag_e2e import all_text

DATOS = {"is_single": True, "age": 38, "profession": "arquitecto"}


class TestFollowupTg:
    def test_no_data(self):
        assert funnel.followup_tg({"funnel_stage": "new"}) == 36

    def test_partial_data_agency_or_none_vs_event(self):
        assert funnel.followup_tg({"funnel_stage": "new", "age": 40}) == 32
        assert funnel.followup_tg({"funnel_stage": "new", "age": 40, "interest": "event"}) == funnel.FU_DATOS_EVENTO

    def test_data_but_no_photo_asks_photos_not_all_ready(self):
        assert funnel.followup_tg({"funnel_stage": "new", **DATOS}) == funnel.FU_FOTOS

    def test_ready_invites_call(self):
        assert funnel.followup_tg({"funnel_stage": "qualified", **DATOS, "photo_received": True}) == funnel.FU_LLAMADA
        assert funnel.followup_tg({"funnel_stage": "qualified", **DATOS, "photo_received": True,
                                   "interest": "event"}) == funnel.FU_LLAMADA_EVENTO

    def test_pitched(self):
        assert funnel.followup_tg({"funnel_stage": "pitched", **DATOS, "photo_received": True}) == 59

    def test_booked_or_not_single_none(self):
        assert funnel.followup_tg({"funnel_stage": "videocall_set", **DATOS}) is None
        assert funnel.followup_tg({"funnel_stage": "new", "videocall_event_id": "e1"}) is None
        assert funnel.followup_tg({"funnel_stage": "new", "is_single": False}) is None

    def test_texts_follow_her_rules(self):
        for t in (funnel.FU_DATOS_EVENTO, funnel.FU_FOTOS, funnel.FU_LLAMADA, funnel.FU_LLAMADA_EVENTO):
            assert "perfil" not in t.lower() and "me avisas" not in t.lower() and "duda" not in t.lower()
            assert t.count("?") <= 1 and t.startswith("Hola [имя]!")


def _stub(monkeypatch, lead):
    monkeypatch.setattr(db, "due_followups", AsyncMock(return_value=[lead]))
    tmpl = AsyncMock(return_value="Hola [имя]! 🤍 escenario"); monkeypatch.setattr(db, "get_scenario_template", tmpl)
    send = AsyncMock(return_value=1); monkeypatch.setattr(sender, "send", send)
    mark = AsyncMock(); monkeypatch.setattr(db, "mark_followup_sent", mark)
    monkeypatch.setattr(scheduler, "_lead_pause", AsyncMock())
    monkeypatch.setattr(db, "get_daily_counter", AsyncMock(return_value=0))
    monkeypatch.setattr(db, "incr_daily_counter", AsyncMock())
    monkeypatch.setattr(scheduler, "_followup_window_open", lambda now=None: True)
    return send, tmpl, mark


@pytest.mark.asyncio
async def test_tg_event_lead_without_photo_gets_photo_followup(monkeypatch):
    lead = {"phone": "tg_1", "funnel_stage": "new", "followup_sent_count": 0, "interest": "event",
            "whatsapp_name": "Iván", "name": None, **DATOS, "photo_received": False}
    send, tmpl, mark = _stub(monkeypatch, lead)
    assert await scheduler.run_followups() == 1
    assert send.call_args.args[1] == [funnel.FU_FOTOS.replace("[имя]", "Iván")]
    tmpl.assert_not_awaited()


@pytest.mark.asyncio
async def test_tg_agency_lead_gets_her_chain(monkeypatch):
    """Интерес теперь читается из базы — её догон агентства срабатывает (раньше интереса в выборке не было)."""
    lead = {"phone": "tg_2", "funnel_stage": "new", "followup_sent_count": 0, "interest": "agency",
            "whatsapp_name": "Juan", "name": None}
    send, tmpl, mark = _stub(monkeypatch, lead)
    assert await scheduler.run_followups() == 1
    assert send.call_args.args[1] == list(servicio.DOGON)


@pytest.mark.asyncio
async def test_tg_no_data_uses_scenario_36(monkeypatch):
    lead = {"phone": "tg_3", "funnel_stage": "new", "followup_sent_count": 0, "interest": None,
            "whatsapp_name": "Leo", "name": None}
    send, tmpl, mark = _stub(monkeypatch, lead)
    assert await scheduler.run_followups() == 1
    assert tmpl.call_args.args[0] == 36


def test_window_10_to_20_mexico():
    # 2026-11-28: Мехико UTC−6
    assert not scheduler._followup_window_open(datetime(2026, 11, 28, 8, 0, tzinfo=timezone.utc))    # 02:00
    assert scheduler._followup_window_open(datetime(2026, 11, 28, 17, 0, tzinfo=timezone.utc))       # 11:00
    assert not scheduler._followup_window_open(datetime(2026, 11, 29, 2, 30, tzinfo=timezone.utc))   # 20:30


@pytest.mark.asyncio
async def test_outside_window_sends_nothing(monkeypatch):
    lead = {"phone": "tg_1", "funnel_stage": "new", "followup_sent_count": 0}
    send, tmpl, mark = _stub(monkeypatch, lead)
    monkeypatch.setattr(scheduler, "_followup_window_open", lambda now=None: False)
    assert await scheduler.run_followups() == 0
    send.assert_not_awaited()


class TestEventTimeMissing:
    S = {"event_time": "", "event_address": "Zona Hotelera, Cancún"}

    def test_reminder_tomorrow(self):
        out = scheduler._fill_event(pr.TEXTS[50][1], self.S)
        assert "[event_time]" not in out and "a las" not in out and "Te espero en [event_address]." in out

    def test_day_of_paid(self):
        assert "te espero ✨" in scheduler._fill_event(pr.TEXTS[47][1], self.S)

    def test_day_of_unpaid(self):
        t = "Hola! Hoy es nuestro evento y empieza a las [event_time], todavía estás a tiempo de sumarte 🤍"
        assert scheduler._fill_event(t, self.S).startswith("Hola! Hoy es nuestro evento, todavía estás a tiempo")

    def test_time_set_kept(self):
        assert "a las [event_time]" in scheduler._fill_event(pr.TEXTS[50][1], {**self.S, "event_time": "8:30 PM"})


class TestPatchReminders:
    def test_forward_revert_and_idempotent(self):
        cur = {sid: old for sid, (old, new) in pr.TEXTS.items()}
        ch, err = pr.plan(cur, revert=False)
        assert not err and set(ch) == {50, 47} and all("duda" not in v for v in ch.values())
        done = {sid: new for sid, (old, new) in pr.TEXTS.items()}
        assert pr.plan(done, revert=False) == ({}, [])
        back, err = pr.plan(done, revert=True)
        assert not err and back == cur

    def test_unexpected_text_refuses(self):
        ch, err = pr.plan({50: "otro texto", 47: pr.TEXTS[47][0]}, revert=False)
        assert err and "№50" in err[0]


@pytest.mark.asyncio
async def test_agent_reply_no_to_dogon_gets_her_text(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {})
    d._add("lead", "Hola")
    for b in servicio.DOGON:
        d._add("anna", b)
    res = await d.say("no")
    assert all_text(res) == [b.replace("¿", "").replace("¡", "") for b in servicio.DOGON_NO] or \
        all_text(res) == list(servicio.DOGON_NO)


@pytest.mark.asyncio
async def test_agent_reply_si_to_dogon_suerte(monkeypatch):
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {})
    d._add("lead", "Hola")
    for b in servicio.DOGON:
        d._add("anna", b)
    res = await d.say("si")
    assert servicio.SUERTE in all_text(res)


# ── правки после ревью 2026-11-28 ──

import agente_tools as at  # noqa: E402


class TestDogonAnswers:
    @pytest.mark.parametrize("t", ["no", "No!", "nop", "no, con nadie", "no la verdad", "todavía no",
                                   "no estoy saliendo con nadie", "sigo soltero", "nada por ahora"])
    def test_no_corto(self, t):
        assert at.dogon_no(t)

    @pytest.mark.parametrize("t", ["no me interesa", "no gracias", "no me escribas", "no tengo tiempo",
                                   "no, cuánto cuesta?", "no busco nada serio", "no quiero"])
    def test_rechazo_no_es_dogon_no(self, t):
        assert not at.dogon_no(t)

    @pytest.mark.parametrize("t", ["si", "Sí", "si claro", "sí, ya tengo novia"])
    def test_si_corto(self, t):
        assert at.dogon_si(t)

    @pytest.mark.parametrize("t", ["si me interesa el evento", "si, cuánto cuesta?", "si quiero info",
                                   "si pero cómo funciona la agencia de ustedes"])
    def test_si_con_interes_no_es_suerte(self, t):
        assert not at.dogon_si(t)


@pytest.mark.asyncio
async def test_agent_reply_no_me_interesa_to_dogon_not_call_invite(monkeypatch):
    """«no me interesa» на её догон — отказ: не зовем на звонок ее текстом DOGON_NO."""
    d, g = dialogo(monkeypatch, {"interest": "agency"}, {})
    d._add("lead", "Hola")
    for b in servicio.DOGON:
        d._add("anna", b)
    res = await d.say("no me interesa")
    assert servicio.DOGON_NO[-1] not in " ".join(all_text(res))


class TestAgeOutOfRange:
    @pytest.mark.parametrize("age", [25, 80])
    def test_no_followup(self, age):
        assert funnel.followup_tg({"funnel_stage": "new", **DATOS, "age": age, "photo_received": True}) is None

    def test_in_range_still_followed(self):
        assert funnel.followup_tg({"funnel_stage": "new", **DATOS, "age": 40, "photo_received": True}) \
            == funnel.FU_LLAMADA


@pytest.mark.asyncio
async def test_none_choice_clears_timer_not_counter(monkeypatch):
    """Не догоняем (звонок назначен) — таймер снимаем, счетчик не трогаем, лид не висит в выборке."""
    lead = {"phone": "tg_9", "funnel_stage": "videocall_set", "followup_sent_count": 0, "interest": "event",
            "whatsapp_name": "Ana", "name": None}
    send, tmpl, mark = _stub(monkeypatch, lead)
    clear = AsyncMock(); monkeypatch.setattr(db, "clear_followup", clear)
    assert await scheduler.run_followups() == 0
    clear.assert_awaited_once_with("tg_9")
    mark.assert_not_awaited()
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_whatsapp_without_key_not_followed(monkeypatch):
    """Бот только в Telegram: без ключа Wazzup WhatsApp-лиду не пишем, таймер снимаем (не долбим каждый час)."""
    monkeypatch.setattr(scheduler.settings, "wazzup_token", "")
    lead = {"phone": "wa_5215511111111", "funnel_stage": "qualified", "followup_sent_count": 0,
            "whatsapp_name": "X", "name": None}
    send, tmpl, mark = _stub(monkeypatch, lead)
    clear = AsyncMock(); monkeypatch.setattr(db, "clear_followup", clear)
    assert await scheduler.run_followups() == 0
    send.assert_not_awaited()
    clear.assert_awaited_once_with("wa_5215511111111")


def test_canal_activo():
    import config
    assert scheduler._canal_activo("tg_1")
    old = config.settings.wazzup_token
    try:
        config.settings.wazzup_token = ""
        assert not scheduler._canal_activo("wa_1")
        config.settings.wazzup_token = "k"
        assert scheduler._canal_activo("wa_1")
    finally:
        config.settings.wazzup_token = old


@pytest.mark.asyncio
async def test_telegram_no_daily_cap_no_pause(monkeypatch):
    """В Telegram лимита в день и пауз между лидами нет (владелица 2026-11-28: «в тг похер скок»)."""
    leads = [{"phone": f"tg_{i}", "funnel_stage": "new", "followup_sent_count": 0, "interest": None,
              "whatsapp_name": "Leo", "name": None} for i in range(3)]
    send, tmpl, mark = _stub(monkeypatch, leads[0])
    monkeypatch.setattr(db, "due_followups", AsyncMock(return_value=leads))
    monkeypatch.setattr(db, "get_daily_counter", AsyncMock(return_value=10_000))   # лимит давно исчерпан
    incr = AsyncMock(); monkeypatch.setattr(db, "incr_daily_counter", incr)
    pause = AsyncMock(); monkeypatch.setattr(scheduler, "_lead_pause", pause)
    assert await scheduler.run_followups() == 3
    incr.assert_not_awaited(); pause.assert_not_awaited()


# ── №59 продающий (владелица 2026-11-28: «да») ──

from scripts import patch_followup59_2026_11_28 as p59  # noqa: E402


def test_pitched_event_gets_event_text_agency_gets_59():
    ready = {"funnel_stage": "pitched", **DATOS, "photo_received": True}
    assert funnel.followup_tg({**ready, "interest": "event"}) == funnel.FU_PRECIO_EVENTO
    assert funnel.followup_tg({**ready, "interest": None}) == 59


def test_event_price_text_her_rules():
    t = funnel.FU_PRECIO_EVENTO
    assert t.startswith("Hola [имя]!") and "¿" not in t and "duda" not in t and "avis" not in t
    assert "perfil " not in t.lower()


def test_patch59_forward_revert_idempotent():
    old, new = p59.TEXTS[59]
    assert p59.plan({59: old}, revert=False) == ({59: new}, [])
    assert p59.plan({59: new}, revert=False) == ({}, [])
    assert p59.plan({59: new}, revert=True) == ({59: old}, [])
    assert p59.plan({59: "otro"}, revert=False)[1]
    assert "si tienes dudas" not in new and "perfiles de nuevas mujeres" in new
