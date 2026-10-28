"""Про ссылку — один раз, после почты (решение владелицы 2026-10-28); бронь помнит свой календарь — напоминание,
перенос и отмена ищут событие там, где оно создано (старые брони в atru8292, новые — в календаре Ани).
Календарь, модель и отправка — заглушки."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

import agenda
import booking
import gcal
import scheduler
import servicio
from config import settings
from tests import agenda_stub
from tests.test_agente_2026_10_26 import EVENTO, dialogo, en_agencia, ya_saludo
from tests.test_google_oauth_2026_10_28 import _Cal, _Events, _Req
from tests.test_llamada_2026_10_27 import _Estado, _ld
from tests.test_rag_e2e import all_text

ANNA = "anna.vorobeva.podcast@gmail.com"
OLD = "atru8292@gmail.com"
CUANDO = agenda_stub.NOW.replace(day=27)          # martes 27 de octubre, 9:00 AM
CONFIRMA = "¡Listo! Te confirmo la videollamada: martes 27 de octubre a las 9:00 AM (hora de CDMX)."
DATOS = ("Te dejo los datos de la videollamada: martes 27 de octubre, 9:00 AM (hora de CDMX). "
         "Link: https://meet.google.com/abc-defg-001")


def _cal():
    return agenda_stub.Calendario.ultimo


def _evento(monkeypatch, meet=False):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True})
    _cal().meet = meet
    ya_saludo(d)
    d._add("anna", agenda.INVITA_EVENTO)
    d._add("anna", agenda.oferta_texto(CUANDO, "evento"))
    return d


def _agencia(monkeypatch, meet=False):
    d, g = dialogo(monkeypatch)
    _cal().meet = meet
    en_agencia(d, invitado=True)
    d._add("anna", agenda.oferta_texto(CUANDO))
    return d


def _sin_link(textos):
    return not any("link" in t.lower() for t in textos)


# ───────────────────────── «sí» без почты: подтверждение без ссылки, потом имя и почта ─────────────────────────

@pytest.mark.parametrize("rama", [_evento, _agencia])
@pytest.mark.asyncio
async def test_si_without_email_no_link_promise(monkeypatch, rama):
    d = rama(monkeypatch)
    res = await d.say("sí")
    assert all_text(res) == [CONFIRMA, servicio.NOMBRE_EMAIL] and _sin_link(all_text(res))


def test_confirmation_text_has_no_link():
    res = booking.Result(booking.Outcome.BOOKED, when=CUANDO)
    assert booking.message_for(res) == CONFIRMA
    assert booking.message_for(booking.Result(booking.Outcome.SAME, when=CUANDO)) == CONFIRMA


# ───────────────────────── почта после записи: с токеном и без ─────────────────────────

@pytest.mark.parametrize("rama", [_evento, _agencia])
@pytest.mark.asyncio
async def test_email_after_booking_without_token(monkeypatch, rama):
    d = rama(monkeypatch)
    await d.say("sí")
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    assert all_text(res) == ["Listo, en un ratito te mando el link 🤍"] and not _cal().attendees


@pytest.mark.parametrize("rama", [_evento, _agencia])
@pytest.mark.asyncio
async def test_email_after_booking_with_token(monkeypatch, rama):
    d = rama(monkeypatch, meet=True)
    await d.say("sí")
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    assert all_text(res) == [DATOS] and _cal().attendees == [("ev1", "carlos.prueba@ejemplo.com")]


# ───────────────────────── «sí» с именем и почтой в одном сообщении — всё в одном ответе ─────────────────────────

@pytest.mark.parametrize("meet,despues", [(False, "Listo, en un ratito te mando el link 🤍"), (True, DATOS)])
@pytest.mark.parametrize("rama,texto", [(_evento, "sí, me llamo Carlos Pérez y mi correo es carlos.prueba@ejemplo.com"),
                                        (_agencia, "Perfecto. Carlos Pérez, carlos.prueba@ejemplo.com")])
@pytest.mark.asyncio
async def test_si_with_name_and_email_one_answer(monkeypatch, rama, texto, meet, despues):
    d = rama(monkeypatch, meet=meet)
    res = await d.say(texto)
    assert all_text(res) == [CONFIRMA, despues] and res["llamada_lista"]
    assert sum("link" in t.lower() for t in all_text(res)) == 1


# ───────────────────────── перенос ─────────────────────────

@pytest.mark.asyncio
async def test_reschedule_without_email_no_link_then_in_booking_calendar(monkeypatch):
    from tests.test_agenda_2026_10_26 import invited
    d, cal = invited(monkeypatch)
    await d.say("sí, mañana a las 10am")
    assert d.lead["extra_data"]["videocall_calendar"] == ANNA         # бронь помнит календарь
    res = await d.say("perdón, mejor el miércoles a las 9am")
    assert all_text(res)[0] == ("¡Listo, lo cambié! Tu videollamada queda para miércoles 28 de octubre a las "
                                "9:00 AM (hora de CDMX).") and _sin_link(all_text(res))
    assert cal.patched_in == [ANNA] and len(cal.created) == 1


def test_reschedule_text_with_email_keeps_link_sentence():
    res = booking.Result(booking.Outcome.RESCHEDULED, when=CUANDO)
    assert booking.message_for(res).endswith("Te paso el link actualizado en un momento 🤍")
    assert booking.calendario_de({"extra_data": {"videocall_calendar": OLD}}) == OLD
    assert booking.calendario_de({"extra_data": {}}) is None and booking.calendario_de({}) is None


# ───────────────────────── gcal: событие ищется в календаре брони ─────────────────────────

class _NotFound(Exception):
    resp = type("R", (), {"status": 404})()


class _PorCalendario:
    """Сервисный аккаунт видит оба календаря: события — {calendarId: {eventId: status}}."""

    def __init__(self, eventos):
        self.eventos = eventos
        self.calls: list[tuple[str, str, str]] = []

    def events(self):
        return self

    def _ev(self, name, kw):
        self.calls.append((name, kw["calendarId"], kw["eventId"]))
        st = self.eventos.get(kw["calendarId"], {}).get(kw["eventId"])
        if st is None:
            raise _NotFound()
        return {"id": kw["eventId"], "status": st}

    def get(self, **kw):
        return _Req(lambda: self._ev("get", kw))

    def patch(self, **kw):
        return _Req(lambda: self._ev("patch", kw))

    def delete(self, **kw):
        return _Req(lambda: self._ev("delete", kw))


@pytest.fixture
def cals(monkeypatch):
    monkeypatch.setattr(settings, "google_calendar_id", ANNA)
    monkeypatch.setattr(settings, "google_calendar_old_ids", OLD)
    monkeypatch.setattr(settings, "google_meet_enabled", False)
    monkeypatch.setattr(gcal, "_ensure_clients", lambda: None)
    sa = _PorCalendario({OLD: {"old1": "confirmed"}, ANNA: {"new1": "confirmed", "gone": "cancelled"}})
    monkeypatch.setattr(gcal, "_calendar", sa)
    return sa


@pytest.mark.asyncio
async def test_old_booking_without_calendar_found_in_old_calendar(cals):
    assert await gcal.event_active("old1") is True                    # не «удалено» из-за смены календаря
    assert [c[1] for c in cals.calls] == [ANNA, OLD]


@pytest.mark.asyncio
async def test_new_booking_looked_up_only_in_its_calendar(cals):
    assert await gcal.event_active("new1", ANNA) is True
    assert await gcal.event_active("old1", OLD) is True
    assert await gcal.event_active("gone", ANNA) is False
    assert await gcal.event_active("missing") is False
    assert [c[1] for c in cals.calls[:2]] == [ANNA, OLD]


@pytest.mark.asyncio
async def test_old_booking_reschedule_and_cancel_in_old_calendar(cals):
    ev = await gcal.patch_event("old1", agenda_stub.NOW)
    assert ev["calendar_id"] == OLD and ("patch", OLD, "old1") in cals.calls
    await gcal.cancel_event("old1")
    assert ("delete", OLD, "old1") in cals.calls
    ev = await gcal.patch_event("new1", agenda_stub.NOW, calendar_id=ANNA)
    assert ev["calendar_id"] == ANNA and ("patch", ANNA, "new1") in cals.calls


@pytest.mark.asyncio
async def test_old_calendar_event_not_touched_as_anna(cals, monkeypatch, tmp_path):
    """Токен Ани не открывает её доступ к прежнему календарю: старые брони — только сервисным аккаунтом."""
    monkeypatch.setattr(settings, "google_meet_enabled", True)
    monkeypatch.setattr(settings, "google_oauth_dir", str(tmp_path))
    (tmp_path / "google-oauth-token.json").write_text("{}")
    owner = _Events("own")
    import google_oauth
    import googleapiclient.discovery
    monkeypatch.setattr(google_oauth, "load_credentials", lambda: object())
    monkeypatch.setattr(googleapiclient.discovery, "build", lambda *a, **k: _Cal(owner))
    gcal.reset_owner()
    try:
        ev = await gcal.patch_event("old1", agenda_stub.NOW, calendar_id=OLD)
        assert ev["calendar_id"] == OLD and not owner.calls
        assert await gcal.add_attendee("old1", "carlos.prueba@ejemplo.com", OLD) is False and not owner.calls
    finally:
        gcal.reset_owner()


# ───────────────────────── напоминание: старая и новая бронь ─────────────────────────

@pytest.mark.asyncio
async def test_reminder_old_and_new_booking(monkeypatch):
    viejo = _ld("wa_5215500000001", 10)                                 # бронь до 2026-10-28: календаря нет
    nuevo = {**_ld("wa_5215500000002", 11), "videocall_calendar": ANNA}
    st = _Estado(monkeypatch, [viejo, nuevo])
    now = datetime(2026, 10, 27, 8, 5, tzinfo=agenda.CDMX).astimezone(timezone.utc)
    assert await scheduler.run_call_reminders(now) == 2
    assert sorted(st.buscado_en, key=str) == sorted([None, ANNA], key=str)
