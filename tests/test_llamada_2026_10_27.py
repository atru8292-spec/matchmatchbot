"""Живой тест на …8880 (решения владелицы 2026-10-27): двойное спасибо, запись только после ясного «да», после
почты — данные звонка или «Listo, en un ratito te mando el link 🤍», напоминание в день звонка как Аня.
Модель, календарь и отправка — заглушки (настоящих событий нет)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import booking
import agenda
import db
import escalation
import gcal
import scheduler
import sender
import servicio
from tests import agenda_stub
from tests.test_agente_2026_10_26 import EVENTO, SALUDO, dialogo, en_agencia, r, ya_saludo
from tests.test_rag_e2e import all_text

CDMX = agenda.CDMX
CUANDO = datetime(2026, 10, 27, 9, 0, tzinfo=CDMX)        # «martes 27 de octubre a las 9:00 AM»
REOFERTA = "¿Te queda bien entonces el martes 27 de octubre a las 9:00 AM, hora de Ciudad de México?"


def _cal():
    return agenda_stub.Calendario.ultimo


def _oferta_evento(d):
    ya_saludo(d)
    d._add("anna", agenda.INVITA_EVENTO)
    d._add("anna", agenda.oferta_texto(CUANDO, "evento"))


# ───────────────────────── 1. двойное спасибо ─────────────────────────

# ───────────────────────── 2. запись только после ясного «да» ─────────────────────────

@pytest.mark.asyncio
async def test_si_with_duration_question_asks_again(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True})
    _oferta_evento(d)
    g.guion["cuánto dura"] = [r(["Son unos 15 minutos 😊"])]
    res = await d.say("Si, cuánto dura la llamada?")
    assert all_text(res) == ["Son unos 15 minutos 😊", REOFERTA] and not _cal().created
    res2 = await d.say("sí")
    assert _cal().created and _cal().minutes == [booking.EVENTO_MIN]
    assert all_text(res2)[0].startswith("¡Listo! Te confirmo la videollamada")


@pytest.mark.asyncio
async def test_si_with_other_question_model_answers_and_asks_again(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True},
                   guion={"trata": [r(["Es para conocerte un poco y contarte del evento."])]})
    _oferta_evento(d)
    res = await d.say("si, y de qué se trata?")
    assert all_text(res) == ["Es para conocerte un poco y contarte del evento.", REOFERTA] and not _cal().created


@pytest.mark.asyncio
async def test_agency_ok_with_duration_30_and_asks_again(monkeypatch):
    d, g = dialogo(monkeypatch)
    en_agencia(d, invitado=True)
    d._add("anna", agenda.oferta_texto(CUANDO))
    g.guion["cuánto dura"] = [r(["Son unos 45 minutos 😊"])]
    res = await d.say("ok, cuánto dura?")
    assert all_text(res) == ["Son unos 45 minutos 😊", REOFERTA] and not _cal().created


@pytest.mark.parametrize("texto", ["sí", "va", "perfecto", "claro", "me queda bien", "ok"])
@pytest.mark.asyncio
async def test_clear_yes_books_right_away(monkeypatch, texto):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True})
    _oferta_evento(d)
    res = await d.say(texto)
    assert _cal().created and all_text(res)[-1] == servicio.NOMBRE_EMAIL


@pytest.mark.parametrize("texto", ["sí, pero no sé si pueda", "Si, cuánto dura la llamada?", "creo que sí"])
def test_not_clear_consent(texto):
    assert not agenda.consentimiento_claro(texto)


def test_reoffer_is_parsed_as_offer():
    assert agenda.ofrecido(REOFERTA, agenda_stub.NOW) == CUANDO


# ───────────────────────── 3. после почты ─────────────────────────

@pytest.mark.asyncio
async def test_after_email_without_meet_link_later(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True})
    _oferta_evento(d)
    await d.say("sí")
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    assert all_text(res) == [agenda.LINK_LUEGO] and res["llamada_lista"] and res.get("meet_link") is None
    assert not _cal().attendees


@pytest.mark.asyncio
async def test_after_email_with_meet_link_details_and_attendee(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True})
    _cal().meet = True
    _oferta_evento(d)
    await d.say("sí")
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    assert all_text(res) == ["Te dejo los datos de la videollamada: martes 27 de octubre, 9:00 AM (hora de CDMX). "
                             "Link: https://meet.google.com/abc-defg-001"]
    assert _cal().attendees == [("ev1", "carlos.prueba@ejemplo.com")]


@pytest.mark.asyncio
async def test_call_ready_alert_with_and_without_meet(monkeypatch):
    sent = AsyncMock()
    monkeypatch.setattr(escalation, "_send_business_alert", sent)
    lead = {"phone": "wa_5215500000007", "name": "Carlos"}
    await escalation.notify_call_ready(lead, "x", cuando="martes 27", evento=True, meet="https://meet.google.com/x")
    assert "Ссылка Meet ушла лиду: https://meet.google.com/x" in sent.call_args.args[0]
    assert "Отправь ему ссылку" not in sent.call_args.args[0]
    await escalation.notify_call_ready(lead, "x", cuando="martes 27", evento=True)
    assert "Отправь ему ссылку" in sent.call_args.args[0]


# ───────────────────────── 4. напоминание в день звонка ─────────────────────────

class _Estado:
    """БД и отправка в памяти: звонки лидов, отметки «напомнили», что ушло."""

    def __init__(self, monkeypatch, leads, settings=None, bypass=()):
        self.leads = {ld["phone"]: {**ld, "reminded": False} for ld in leads}
        self.enviados: list[tuple[str, list[str]]] = []
        self.deleted: set[str] = set()
        self.buscado_en: list[str | None] = []   # calendar_id, с которым искали событие

        async def due(start, end, limit=30):
            return [dict(ld) for ld in self.leads.values() if not ld["reminded"] and ld.get("videocall_event_id")
                    and start <= ld["videocall_at"] <= end]

        async def mark(phone):
            self.leads[phone]["reminded"] = True

        async def send(phone, msgs, **kw):
            self.enviados.append((phone, msgs))
            return len(msgs)

        async def active(event_id, calendar_id=None):
            self.buscado_en.append(calendar_id)
            return event_id not in self.deleted
        monkeypatch.setattr(db, "get_settings", AsyncMock(return_value=settings or {"bot_paused": "0"}))
        monkeypatch.setattr(db, "due_call_reminders", due)
        monkeypatch.setattr(db, "mark_videocall_reminded", mark)
        monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset(bypass)))
        monkeypatch.setattr(sender, "send", send)
        monkeypatch.setattr(gcal, "event_active", active)


def _ld(phone, h, m=0, day=27):
    return {"phone": phone, "videocall_at": datetime(2026, 10, day, h, m, tzinfo=CDMX).astimezone(timezone.utc),
            "videocall_event_id": f"ev-{phone}"}


def _t(h, m=0, day=27):
    return datetime(2026, 10, day, h, m, tzinfo=CDMX).astimezone(timezone.utc)


@pytest.mark.asyncio
async def test_reminder_at_8am(monkeypatch):
    st = _Estado(monkeypatch, [_ld("wa_5215500000011", 11)])
    assert await scheduler.run_call_reminders(_t(7, 59)) == 0
    assert await scheduler.run_call_reminders(_t(8, 0)) == 1
    assert st.enviados == [("wa_5215500000011", ["buenos dias! tenemos una llamada hoy a las 11am"])]


@pytest.mark.asyncio
async def test_reminder_early_call_one_hour_before(monkeypatch):
    st = _Estado(monkeypatch, [_ld("wa_5215500000012", 8, 30)])
    assert await scheduler.run_call_reminders(_t(7, 25)) == 0
    assert await scheduler.run_call_reminders(_t(7, 30)) == 1
    assert st.enviados[0][1] == ["buenos dias! tenemos una llamada hoy a las 8:30am"]


@pytest.mark.asyncio
async def test_reminder_once_even_after_restart(monkeypatch):
    st = _Estado(monkeypatch, [_ld("wa_5215500000013", 13)])
    await scheduler.run_call_reminders(_t(8, 0))
    await scheduler.run_call_reminders(_t(8, 5))           # следующий тик или после рестарта — отметка в БД
    assert len(st.enviados) == 1 and st.enviados[0][1] == ["buenos dias! tenemos una llamada hoy a las 1pm"]


@pytest.mark.asyncio
async def test_reminder_not_for_cancelled_or_deleted(monkeypatch):
    cancelado = {**_ld("wa_5215500000014", 11), "videocall_event_id": None}
    borrado = _ld("wa_5215500000015", 11)
    st = _Estado(monkeypatch, [cancelado, borrado])
    st.deleted.add(borrado["videocall_event_id"])
    assert await scheduler.run_call_reminders(_t(8, 0)) == 0 and not st.enviados


@pytest.mark.asyncio
async def test_reminder_rescheduled_goes_to_new_time(monkeypatch):
    st = _Estado(monkeypatch, [_ld("wa_5215500000016", 11)])
    st.leads["wa_5215500000016"].update(videocall_at=_t(10, 0, day=28))      # перенесли на 28-е
    assert await scheduler.run_call_reminders(_t(8, 0)) == 0
    assert await scheduler.run_call_reminders(_t(8, 0, day=28)) == 1
    assert st.enviados[0][1] == ["buenos dias! tenemos una llamada hoy a las 10am"]


def test_reschedule_resets_reminder_flag():
    import inspect
    src = inspect.getsource(db.set_videocall_booking)
    assert "videocall_reminded_at = CASE WHEN $6::boolean THEN now() END" in src   # перенос — заново (NULL)


def test_same_day_booking_skips_morning_reminder():
    """Записался в день звонка — «buenos dias! tenemos una llamada hoy» не шлем (тест Арины 2026-12-11)."""
    from datetime import datetime as dt
    from zoneinfo import ZoneInfo
    mx = ZoneInfo("America/Mexico_City")
    ahora = dt(2026, 12, 11, 9, 7, tzinfo=mx)
    assert db.sin_recordatorio_hoy(dt(2026, 12, 11, 12, 0, tzinfo=mx), ahora)
    assert not db.sin_recordatorio_hoy(dt(2026, 12, 12, 9, 0, tzinfo=mx), ahora)          # завтра — напомним
    assert db.sin_recordatorio_hoy(dt(2026, 12, 12, 1, 0, tzinfo=ZoneInfo("UTC")), ahora)  # 19:00 11-го в Мехико
    assert not db.sin_recordatorio_hoy(None, ahora)


@pytest.mark.asyncio
async def test_reminder_pause_real_lead_no_test_number_yes(monkeypatch):
    st = _Estado(monkeypatch, [_ld("wa_5215500000017", 11), _ld("wa_79635708880", 11)],
                 settings={"bot_paused": "1"}, bypass={"wa_79635708880"})
    assert await scheduler.run_call_reminders(_t(8, 0)) == 1
    assert [p for p, _ in st.enviados] == ["wa_79635708880"]


@pytest.mark.asyncio
async def test_reminder_switch_off(monkeypatch):
    st = _Estado(monkeypatch, [_ld("wa_5215500000018", 11)], settings={"call_reminder_enabled": "0"})
    assert await scheduler.run_call_reminders(_t(8, 0)) == 0 and not st.enviados


@pytest.mark.asyncio
async def test_reminder_not_late_in_the_day(monkeypatch):
    """Тик пропустили (сервер стоял) — «buenos dias» днём не шлём."""
    st = _Estado(monkeypatch, [_ld("wa_5215500000019", 16)])
    assert await scheduler.run_call_reminders(_t(15, 0)) == 0 and not st.enviados


def test_hora_ana_format():
    assert [scheduler.hora_ana(_t(h, m)) for h, m in ((9, 0), (11, 30), (13, 0), (8, 30))] == ["9am", "11:30am", "1pm", "8:30am"]
