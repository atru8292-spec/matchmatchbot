"""Аудит рассылок по времени (2026-12-11): регрессии на семь найденных ошибок.

1. перенос звонка в календаре на сегодня — через минуту «buenos dias! tenemos una llamada hoy»;
2. билет прошлого ивента считался оплатой текущего (тексты оплатившего, «cómo te fue ayer?», выпадал из «после звонка»);
3. напоминание в день ивента и «aquí apartas tu lugar» после начала ивента;
4. в один тик за день до ивента — догон, «после звонка» и T-1 с фото одному лиду;
5. лист ожидания («no puedo» → «te apunto para el siguiente evento») и «no me interesa» получали рассылки ивента;
6. сказавший «ya pagué» продолжал получать «купи билет»;
7. «после звонка» через 52 дня после звонка.

Без БД: SQL проверяем по тексту запроса (FakePool), логику — на подмененных db/sender.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

import db
import funnel
import interes
import main
import memory
import scheduler
import seguimientos
import sender
import tras_llamada

CDMX = ZoneInfo("America/Mexico_City")
DESDE = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)       # когда объявлен декабрьский ивент


def mx(y, m, d, h, mi=0) -> datetime:
    return datetime(y, m, d, h, mi, tzinfo=CDMX)


class FakePool:
    """Заглушка asyncpg.Pool: запоминает SQL и параметры."""

    def __init__(self):
        self.fetchrow = AsyncMock(return_value=None)
        self.fetch = AsyncMock(return_value=[])
        self.execute = AsyncMock()
        self.fetchval = AsyncMock(return_value=None)


@pytest.fixture()
def pool(monkeypatch):
    fake = FakePool()
    monkeypatch.setattr(db, "_pool", fake)
    return fake


def _sql_ok(sql: str, params: list) -> None:
    """Структура запроса без настоящей БД: скобки сходятся, номера параметров $1..$N совпадают с переданными."""
    assert sql.count("(") == sql.count(")"), sql
    nums = {int(n) for n in re.findall(r"\$(\d+)", sql)}
    assert nums == set(range(1, len(params) + 1)), (sorted(nums), len(params))


# ───────────── 1. перенос звонка на сегодня ─────────────

async def test_move_videocall_to_today_counts_as_reminded(pool):
    """Звонок перенесли в календаре на сегодня — утреннее «buenos dias» не шлем (как запись в тот же день)."""
    hoy = datetime.now(CDMX).replace(hour=23, minute=59, second=59, microsecond=0)
    old = hoy + timedelta(days=2)
    await db.move_videocall("tg_1", hoy, "ev1", old)
    sql, *params = pool.fetchrow.await_args.args
    assert "videocall_reminded_at = CASE WHEN $5::boolean THEN now() END" in sql
    assert params[-1] is True
    _sql_ok(sql, params)


async def test_move_videocall_to_another_day_reminds_again(pool):
    """Перенос на другой день — напоминание заново (NULL), подтверждение старого времени снимаем."""
    manana = (datetime.now(CDMX) + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    await db.move_videocall("tg_1", manana, "ev1", manana + timedelta(days=1))
    sql, *params = pool.fetchrow.await_args.args
    assert params[-1] is False
    assert "- 'call_confirm'" in sql


async def test_move_to_today_leaves_nothing_for_morning_reminder(monkeypatch):
    """Перенос на сегодня в «базе»: отметка напоминания стоит — due_call_reminders (reminded_at IS NULL) его не возьмет."""
    hoy = datetime.now(CDMX).replace(hour=23, minute=59, second=0, microsecond=0)
    lead = {"phone": "tg_1", "videocall_at": hoy + timedelta(days=3), "videocall_event_id": "ev1",
            "videocall_reminded_at": None}

    class Pool(FakePool):
        def __init__(self):
            super().__init__()

            async def fetchrow(sql, phone, start, ev, old, recordado):
                lead["videocall_at"] = start
                lead["videocall_reminded_at"] = datetime.now(timezone.utc) if recordado else None
                return {"phone": phone}
            self.fetchrow = AsyncMock(side_effect=fetchrow)

    monkeypatch.setattr(db, "_pool", Pool())
    assert await db.move_videocall("tg_1", hoy, "ev1", lead["videocall_at"]) is True
    assert lead["videocall_reminded_at"] is not None       # due_call_reminders его уже не выберет


# ───────────── 2. билет именно на этот ивент ─────────────

def _ev(**kw):
    return {"event_active": "1", "event_date": "2026-12-12", "event_time": "8:30 PM",
            "event_start": "8:30 PM", "event_address": "Polanco", **kw}


@pytest.fixture()
def recordatorios(monkeypatch):
    """Рассылка напоминаний об ивенте без БД: что ушло и кому."""
    st = {"settings": _ev(), "rows": [], "sent": [], "photos": []}

    async def get_settings(keys):
        return {k: v for k, v in st["settings"].items() if k in keys}

    async def tmpl(sid):
        return {scheduler.REMIND_DAY_SCENARIO: "A hoy sin link",
                scheduler.REMIND_DAY_UNPAID_SCENARIO: "B hoy con [event_link]",
                scheduler.REMIND_1D_SCENARIO: "pagado mañana [hora]",
                scheduler.CHECKIN_MORNING_SCENARIO: "cómo te fue ayer?"}.get(sid, "x")

    async def send(phone, bubbles, **kw):
        st["sent"].append((phone, bubbles, kw))
        return 1

    async def photos(phone, event_date=None):
        st["photos"].append(phone)

    monkeypatch.setattr(db, "get_settings", AsyncMock(side_effect=get_settings))
    monkeypatch.setattr(db, "get_setting", AsyncMock(return_value=None))
    monkeypatch.setattr(db, "get_scenario_template", AsyncMock(side_effect=tmpl))
    st["recips"] = AsyncMock(side_effect=lambda *a, **k: list(st["rows"]))
    monkeypatch.setattr(db, "event_recipients", st["recips"])
    monkeypatch.setattr(db, "event_reminder_sent", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "log_event_reminder", AsyncMock())
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(memory, "evento_desde", AsyncMock(return_value=DESDE), raising=False)
    monkeypatch.setattr(sender, "send", AsyncMock(side_effect=send))
    monkeypatch.setattr(scheduler.actions, "send_event_photos", AsyncMock(side_effect=photos))
    monkeypatch.setattr(scheduler, "_lead_pause", AsyncMock())
    monkeypatch.setattr(scheduler.settings, "wazzup_token", "test")
    return st


def _row(phone, stage="qualified", **kw):
    return {"phone": phone, "whatsapp_name": None, "name": None, "funnel_stage": stage,
            "pagado": False, "pago_avisado": False, **kw}


async def test_past_event_buyer_gets_unpaid_day_of_text(recordatorios):
    """Купил билет в ноябре (стадия «Купил билет»), на декабрьский не покупал — в день ивента текст со ссылкой и фото,
    а не текст оплатившего гостя."""
    recordatorios["rows"] = [_row("tg_nov", "event_attended", pagado=False)]
    assert await scheduler.run_event_reminders(now=mx(2026, 12, 12, 12)) == 1
    phone, bubbles, kw = recordatorios["sent"][0]
    assert bubbles == ["B hoy con [event_link]"] and kw.get("allow_repeat_links") is True
    assert recordatorios["photos"] == ["tg_nov"]


async def test_past_event_buyer_gets_unpaid_t1_text(recordatorios):
    recordatorios["rows"] = [_row("tg_nov", "event_attended", pagado=False)]
    assert await scheduler.run_event_reminders(now=mx(2026, 12, 11, 12)) == 1
    assert "[event_link]" in recordatorios["sent"][0][1][-1]
    assert recordatorios["photos"] == ["tg_nov"]


async def test_current_ticket_without_stage_is_paid(recordatorios):
    """Билет на этот ивент (pagado из SQL) — текст оплатившего, без ссылки и фото."""
    recordatorios["rows"] = [_row("tg_dic", "videocall_set", pagado=True)]
    assert await scheduler.run_event_reminders(now=mx(2026, 12, 12, 12)) == 1
    assert recordatorios["sent"][0][1] == ["A hoy sin link"] and recordatorios["photos"] == []


async def test_checkin_only_current_ticket_and_desde_passed(recordatorios):
    """«cómo te fue ayer?» — только с билетом на этот ивент; дата объявления ивента уходит в выборку."""
    await scheduler.run_event_reminders(now=mx(2026, 12, 13, 12))
    kw = recordatorios["recips"].await_args.kwargs
    assert kw["only_paid"] is True and kw["desde"] == DESDE and "only_stages" not in kw


async def test_event_recipients_sql_paid_for_this_event(pool):
    await db.event_recipients(["lost"], "remind_day", "2026-12-12", desde=DESDE)
    sql, *params = pool.fetch.await_args.args
    assert "AS pagado" in sql and "bd.event_date = ($3::text)::date" in sql
    assert "'event_guests'->($3::text)->>'status' IN ('paid', 'attended')" in sql
    assert "bf.changed_at >= $7::timestamptz" in sql
    assert params[-1] == DESDE
    _sql_ok(sql, params)


async def test_tras_llamada_query_no_longer_excludes_by_stage(pool):
    """Покупатель прошлого ивента получает «после звонка» о новом: исключаем по билету на этот ивент, не по стадии."""
    await db.deals_esperando_pago("2026-12-12", DESDE)
    sql, *params = pool.fetch.await_args.args
    assert "<> 'event_attended'" not in sql
    assert "NOT (EXISTS (SELECT 1 FROM deals bd" in sql
    assert params == ["2026-12-12", DESDE]
    _sql_ok(sql, params)


async def test_tras_llamada_query_bad_date_not_cast(pool):
    """Пустая/кривая дата ивента не уходит в ::date (уронила бы весь запрос) — None."""
    await db.deals_esperando_pago("", None)
    assert pool.fetch.await_args.args[1:] == (None, None)


# ───────────── 3. после начала ивента ─────────────

@pytest.mark.parametrize("raw, esperado", [
    ("8:30 PM", (20, 30)), ("20:30", (20, 30)), ("8pm", (20, 0)), ("8:30 p. m.", (20, 30)),
    ("20 hrs", (20, 0)), ("7:00", (19, 0)), ("9:00 am", (9, 0)), ("", None), ("pronto", None), ("8", None),
])
def test_hora_inicio(raw, esperado):
    h = interes.hora_inicio({"event_start": raw})
    assert (None if h is None else (h.hour, h.minute)) == esperado


async def test_no_day_of_reminder_after_start(recordatorios):
    """Ивент в 19:00, тик в 19:30 — «hoy… todavía estás a tiempo» не шлем; в 18:00 — шлем."""
    recordatorios["settings"] = _ev(event_start="7:00 PM", event_time="7:00 PM")
    recordatorios["rows"] = [_row("tg_1")]
    assert await scheduler.run_event_reminders(now=mx(2026, 12, 12, 19, 30)) == 0
    recordatorios["recips"].assert_not_awaited()
    assert await scheduler.run_event_reminders(now=mx(2026, 12, 12, 18, 0)) == 1


async def test_day_of_batch_stops_when_event_starts(recordatorios, monkeypatch):
    """Порция идет с паузами между лидами — ивент начался посреди нее: остальным не шлем."""
    import asyncio
    recordatorios["settings"] = _ev(event_start="7:00 PM", event_time="7:00 PM")
    recordatorios["rows"] = [_row("tg_1"), _row("tg_2")]

    async def pausa(_):
        await asyncio.sleep(0.6)
    monkeypatch.setattr(scheduler, "_lead_pause", pausa)
    casi = mx(2026, 12, 12, 18, 59).replace(second=59, microsecond=500000)       # за полсекунды до начала
    assert await scheduler.run_event_reminders(now=casi) == 1
    assert [p for p, _, _ in recordatorios["sent"]] == ["tg_1"]


async def test_unknown_start_keeps_old_behaviour(recordatorios):
    recordatorios["settings"] = _ev(event_start="", event_time="")
    recordatorios["rows"] = [_row("tg_1")]
    assert await scheduler.run_event_reminders(now=mx(2026, 12, 12, 19, 30)) == 1


@pytest.fixture()
def tl(monkeypatch):
    """«После звонка» без БД (как в test_guion_evento_2026_12_07)."""
    st = {"settings": {"event_active": "1", "event_date": "2026-12-12", "event_start": "7:00 PM"}}
    monkeypatch.setattr(db, "get_settings", AsyncMock(side_effect=lambda keys: dict(st["settings"])))
    st["rows"] = [{"id": 5, "phone": "tg_1", "name": "Juan", "extra_data": {}, "event_date": None,
                   "stage_changed_at": mx(2026, 12, 12, 12) - timedelta(days=2, hours=1)}]
    st["query"] = AsyncMock(side_effect=lambda *a: st["rows"])
    monkeypatch.setattr(db, "deals_esperando_pago", st["query"])
    monkeypatch.setattr(db, "marcar_tras_llamada", AsyncMock())
    monkeypatch.setattr(db, "get_setting", AsyncMock(return_value=None))
    monkeypatch.setattr(memory, "evento_desde", AsyncMock(return_value=DESDE), raising=False)
    st["send"] = AsyncMock(return_value=2)
    monkeypatch.setattr(sender, "send", st["send"])
    return st


async def test_tras_llamada_not_after_event_start(tl):
    assert await tras_llamada.run(mx(2026, 12, 12, 19, 30)) == 0
    tl["send"].assert_not_awaited()


async def test_tras_llamada_before_start_on_event_day_goes(tl):
    """До начала ивента (и лиду вне аудитории напоминаний) — уходит, как раньше; дата и desde — в выборку."""
    assert await tras_llamada.run(mx(2026, 12, 12, 12)) == 1
    assert tl["query"].await_args.args == ("2026-12-12", DESDE)


# ───────────── 4. один проактивный текст за раз ─────────────

async def test_due_followups_sql_20h_and_event_audience(pool):
    await db.due_followups(["lost"], 3, 24, limit=10, sin_audiencia_evento=True)
    sql, *params = pool.fetch.await_args.args
    assert "s20.direction = 'outbound' AND s20.created_at > now() - interval '20 hours'" in sql
    assert "NOT ($6::boolean AND COALESCE(l.selected_service, '') = 'event')" in sql
    assert params[-1] is True
    _sql_ok(sql, params)


async def test_tras_llamada_query_20h_guard(pool):
    await db.deals_esperando_pago("2026-12-12", DESDE)
    assert "interval '20 hours'" in pool.fetch.await_args.args[0]


@pytest.mark.parametrize("now, esperado", [
    (mx(2026, 12, 11, 10, 5), True),       # T-1
    (mx(2026, 12, 12, 10, 5), True),       # день ивента
    (mx(2026, 12, 9, 10, 5), False),
    (mx(2026, 12, 13, 10, 5), False),
])
async def test_run_followups_skips_event_audience_on_reminder_days(monkeypatch, now, esperado):
    q = AsyncMock(return_value=[])
    monkeypatch.setattr(db, "due_followups", q)
    monkeypatch.setattr(db, "get_daily_counter", AsyncMock(return_value=0))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value=_ev()))
    await scheduler.run_followups(now)
    assert q.await_args.kwargs["sin_audiencia_evento"] is esperado


async def test_tras_llamada_t1_leaves_it_to_event_reminder(tl):
    """За день до ивента лиду из аудитории напоминаний «после звонка» не шлем — ему уйдет T-1; остальным шлем."""
    hoy = mx(2026, 12, 11, 10, 5)
    tl["rows"] = [
        {"id": 5, "phone": "tg_1", "name": "Juan", "extra_data": {}, "event_date": None, "selected_service": "event",
         "mode": "auto", "stage_changed_at": hoy - timedelta(days=2, hours=1)},
        {"id": 6, "phone": "tg_2", "name": "Luis", "extra_data": {}, "event_date": None, "selected_service": None,
         "mode": "auto", "stage_changed_at": hoy - timedelta(days=2, hours=1)}]
    assert await tras_llamada.run(hoy) == 1
    assert tl["send"].await_args.args[0] == "tg_2"


async def test_seguimientos_skip_event_audience_on_t1(monkeypatch):
    rule = {"id": "r1", "text": "Hola [nombre]!", "interest": "any", "trigger": "silence", "days": 3,
            "stages": [], "media": [], "enabled": True}
    monkeypatch.setattr(seguimientos, "get_rules", AsyncMock(return_value=[rule]))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value=_ev()))
    monkeypatch.setattr(db, "cfu_candidates", AsyncMock(return_value=[
        {"phone": "tg_1", "name": "Juan", "selected_service": "event"},
        {"phone": "tg_2", "name": "Luis", "selected_service": None}]))
    monkeypatch.setattr(db, "cfu_mark", AsyncMock())
    send = AsyncMock(return_value=1)
    monkeypatch.setattr(sender, "send", send)
    assert await seguimientos.run(mx(2026, 12, 11, 12)) == 1
    assert [c.args[0] for c in send.await_args_list] == ["tg_2"]
    db.cfu_mark.assert_awaited_once_with("tg_2", "r1")      # пропущенному отметку не ставим — уйдет позже


# ───────────── 5. лист ожидания и «no me interesa» ─────────────

def test_nurture_excluded_from_event_reminders():
    assert "nurture" in funnel.EVENT_REMINDER_EXCLUDE_STAGES


async def test_event_recipients_sql_excludes_waitlist(pool):
    await db.event_recipients(["lost", "rejected", "nurture"], "remind_1d", "2026-12-12", desde=DESDE)
    sql, *params = pool.fetch.await_args.args
    assert "AND NOT (EXISTS (SELECT 1 FROM deals ed WHERE" in sql
    assert "ed.status = 'deferred'" in sql and "ed.stage_changed_at >= $7::timestamptz" in sql
    assert "rag_estado->>'espera_siguiente_evento'" in sql
    assert "rag_estado->>'espera_desde')::timestamptz >= $7::timestamptz" in sql   # флаг без даты — не навсегда
    # Instagram/фото на проверке — рассылка со ссылкой идет (владелица 2026-11-27), не исключаем
    assert "red_pendiente" not in sql and "foto_pendiente" not in sql


@pytest.mark.parametrize("lead", [
    {"en_espera": True},
    {"rag_estado": {"espera_siguiente_evento": True}},
])
def test_followup_tg_skips_waitlist(lead):
    base = {"funnel_stage": "pitched", "is_single": True, "age": 40, "profession": "abogado",
            "photo_received": True, "interest": "event"}
    assert funnel.followup_tg(base) == funnel.FU_PRECIO_EVENTO          # без листа ожидания — «todavía estás a tiempo»
    assert funnel.followup_tg({**base, **lead}) is None
    assert funnel.followup_scenario_for({**base, **lead}) is None


async def test_run_followups_waitlist_clears_timer_sends_nothing(monkeypatch):
    lead = {"phone": "tg_1", "funnel_stage": "pitched", "followup_sent_count": 0, "interest": "event",
            "is_single": True, "age": 40, "profession": "abogado", "photo_received": True, "en_espera": True}
    monkeypatch.setattr(db, "due_followups", AsyncMock(return_value=[lead]))
    monkeypatch.setattr(db, "get_daily_counter", AsyncMock(return_value=0))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={}))
    clear = AsyncMock(); monkeypatch.setattr(db, "clear_followup", clear)
    send = AsyncMock(return_value=1); monkeypatch.setattr(sender, "send", send)
    assert await scheduler.run_followups(mx(2026, 12, 5, 12)) == 0
    send.assert_not_awaited()
    clear.assert_awaited_once_with("tg_1")


async def test_due_followups_selects_waitlist(pool):
    await db.due_followups(["lost"], 3, 24)
    assert "AS en_espera" in pool.fetch.await_args.args[0]


# ───────────── 6. «ya pagué» ─────────────

async def test_payment_reply_persists_marker(monkeypatch):
    """Бот ответил «Ahora lo confirmo y te escribo» → отметка pago_avisado с датой текущего ивента."""
    monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
    monkeypatch.setattr(main.escalation, "notify_payment", AsyncMock())
    monkeypatch.setattr(main.sender, "send", AsyncMock(return_value=1))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"event_date": "2026-12-12"}))
    marca = AsyncMock(); monkeypatch.setattr(db, "marcar_pago_avisado", marca)
    await main._payment_reply("tg_1", {"phone": "tg_1"}, posible=False, detalle=None)
    marca.assert_awaited_once_with("tg_1", "2026-12-12")


async def test_marcar_pago_avisado_sql(pool):
    await db.marcar_pago_avisado("tg_1", "2026-12-12")
    sql, *params = pool.execute.await_args.args
    assert "jsonb_build_object('pago_avisado'" in sql and "'event_date', $2::text" in sql
    assert params == ["tg_1", "2026-12-12"]
    _sql_ok(sql, params)


async def test_tras_llamada_query_skips_said_paid_and_dead_check_gone(pool):
    await db.deals_esperando_pago("2026-12-12", DESDE)
    sql = pool.fetch.await_args.args[0]
    assert "extra_data->'rag_estado'" not in sql               # мертвая проверка: rag_estado — своя колонка
    assert "NOT COALESCE(l.extra_data->'pago_avisado'->>'event_date' = $1::text" in sql
    assert "interval '48 hours'" in sql                                   # ложное «ya pagué» не навсегда
    assert "rag_estado->>'espera_siguiente_evento'" in sql and "ed.status = 'deferred'" in sql   # лист ожидания


async def test_event_recipients_select_pago_avisado(pool):
    await db.event_recipients([], "remind_1d", "2026-12-12")
    assert "l.extra_data->'pago_avisado'->>'event_date' = $3::text" in pool.fetch.await_args.args[0]


async def test_said_paid_gets_no_ticket_pitch(recordatorios):
    """Написал «ya pagué», ждет подтверждения — T-1 и день ивента без ссылки на билет и без фото."""
    recordatorios["rows"] = [_row("tg_1", "pitched", pago_avisado=True)]
    assert await scheduler.run_event_reminders(now=mx(2026, 12, 11, 12)) == 1
    assert recordatorios["sent"][-1][1] == ["pagado mañana 8:30 PM"] and recordatorios["photos"] == []
    assert await scheduler.run_event_reminders(now=mx(2026, 12, 12, 12)) == 1
    assert recordatorios["sent"][-1][1] == ["A hoy sin link"] and recordatorios["photos"] == []


# ───────────── 7. срок давности «после звонка» ─────────────

async def test_tras_llamada_old_proposal_not_sent(tl):
    """Сделка «ждет оплаты» с 20 октября — 52 дня спустя «¿te animas a venir al evento del 12?» не шлем."""
    hoy = mx(2026, 12, 9, 12)
    tl["rows"][0]["stage_changed_at"] = datetime(2026, 10, 20, 18, 0, tzinfo=timezone.utc)
    assert await tras_llamada.run(hoy) == 0
    tl["send"].assert_not_awaited()
    tl["rows"][0]["stage_changed_at"] = hoy - timedelta(days=6)        # свежий звонок — уходит (только 5-й день)
    assert await tras_llamada.run(hoy) == 1


async def test_tras_llamada_other_event_not_sent(tl):
    hoy = mx(2026, 12, 9, 12)
    tl["rows"][0].update(stage_changed_at=hoy - timedelta(days=2, hours=1), event_date=date(2026, 11, 14))
    assert await tras_llamada.run(hoy) == 0
    tl["rows"][0]["event_date"] = date(2026, 12, 12)
    assert await tras_llamada.run(hoy) == 1


def test_waitlist_flag_without_announcement_date_counts_for_followups():
    """В догонах (desde = NULL) флаг листа ожидания действует и без даты (ревью 2026-12-11)."""
    sql = db.sql_en_espera("l", "NULL")
    assert "NULL::timestamptz IS NULL OR COALESCE((l.rag_estado->>'espera_desde')" in sql
