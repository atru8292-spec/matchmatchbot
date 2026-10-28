"""Календарь от имени Ани через OAuth (2026-10-28): событие с Meet, лид в гостях, данные звонка лиду, отзыв токена,
переход на сервисный аккаунт, алерт раз в сутки, страница входа. Google, Telegram и модель — заглушки."""
from __future__ import annotations

import json
import os
import stat
import time
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError

import agenda
import booking
import escalation
import gcal
import google_oauth
from config import settings
from tests import agenda_stub
from tests.test_agente_2026_10_26 import EVENTO, dialogo, ya_saludo
from tests.test_rag_e2e import all_text

CAL = "anna.vorobeva.podcast@gmail.com"
CLIENT = {"web": {"client_id": "cid.apps.googleusercontent.com", "client_secret": "sekret",
                  "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                  "token_uri": "https://oauth2.googleapis.com/token",
                  "redirect_uris": ["https://2-26-71-254.sslip.io/oauth/google/callback"]}}


class _Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class _Events:
    """events() календаря в памяти: пишет вызовы, error — исключение на каждый запрос."""

    def __init__(self, who, error=None, meet=True):
        self.who, self.error, self.meet = who, error, meet
        self.calls: list[tuple[str, dict]] = []
        self.store: dict[str, dict] = {}

    def _do(self, name, kw, result):
        def run():
            self.calls.append((name, kw))
            if self.error:
                raise self.error
            return result()
        return _Req(run)

    def insert(self, **kw):
        def res():
            eid = f"{self.who}{len(self.store) + 1}"
            ev = {"id": eid, "htmlLink": f"https://calendar.google.com/{eid}", **kw["body"]}
            if "conferenceData" in kw["body"] and self.meet:
                ev["hangoutLink"] = "https://meet.google.com/abc-defg-hij"
            self.store[eid] = ev
            return ev
        return self._do("insert", kw, res)

    def get(self, **kw):
        return self._do("get", kw, lambda: self.store.get(kw["eventId"], {"id": kw["eventId"]}))

    def patch(self, **kw):
        return self._do("patch", kw, lambda: {"id": kw["eventId"], **kw["body"]})

    def delete(self, **kw):
        return self._do("delete", kw, lambda: {})


class _Cal:
    def __init__(self, events):
        self._e = events

    def events(self):
        return self._e


@pytest.fixture
def oauth(tmp_path, monkeypatch):
    """Каталог OAuth во временной папке, клиент Web application, флаг Meet включён, Telegram — заглушка."""
    monkeypatch.setattr(settings, "google_oauth_dir", str(tmp_path))
    monkeypatch.setattr(settings, "google_calendar_id", CAL)
    monkeypatch.setattr(settings, "google_meet_enabled", True)
    (tmp_path / "google-oauth-web-client.json").write_text(json.dumps(CLIENT))
    tg = AsyncMock(return_value=True)
    monkeypatch.setattr(escalation, "_send_telegram", tg)
    gcal.reset_owner()
    yield tmp_path, tg
    gcal.reset_owner()


def _with_token(tmp_path):
    (tmp_path / "google-oauth-token.json").write_text(json.dumps({"refresh_token": "rt"}))


def _clients(monkeypatch, owner_error=None, meet=True):
    """Календарь Ани (owner) и сервисного аккаунта (sa) — в памяти."""
    owner, sa = _Events("own", owner_error, meet), _Events("sa")
    monkeypatch.setattr(gcal, "_ensure_clients", lambda: None)
    monkeypatch.setattr(gcal, "_calendar", _Cal(sa))
    monkeypatch.setattr(google_oauth, "load_credentials", lambda: object() if google_oauth.has_token() else None)
    import googleapiclient.discovery
    monkeypatch.setattr(googleapiclient.discovery, "build", lambda *a, **k: _Cal(owner))
    return owner, sa


# ───────────────────────── событие с Meet от имени Ани ─────────────────────────

@pytest.mark.asyncio
async def test_event_with_meet_created_as_anna(oauth, monkeypatch):
    tmp, tg = oauth
    _with_token(tmp)
    owner, sa = _clients(monkeypatch)
    start = agenda_stub.NOW
    ev = await gcal.create_event("Videollamada MatchMatch — Carlos [Аня]", start, "Videollamada de 30 min.", "3")
    assert ev["meet_link"] == "https://meet.google.com/abc-defg-hij" and ev["event_id"] == "own1"
    name, kw = owner.calls[0]
    assert name == "insert" and kw["calendarId"] == CAL and kw["conferenceDataVersion"] == 1
    assert kw["sendUpdates"] == "all"
    assert kw["body"]["conferenceData"]["createRequest"]["conferenceSolutionKey"] == {"type": "hangoutsMeet"}
    assert kw["body"]["summary"] == "Videollamada MatchMatch — Carlos [Аня]"
    assert kw["body"]["start"]["timeZone"] == "America/Mexico_City"
    assert not sa.calls and not tg.called


@pytest.mark.asyncio
async def test_meet_pending_reads_event_again(oauth, monkeypatch):
    tmp, _ = oauth
    _with_token(tmp)
    owner, _sa = _clients(monkeypatch, meet=False)
    owner.store["own1"] = {"id": "own1", "hangoutLink": "https://meet.google.com/later"}
    orig = owner.insert

    def insert(**kw):          # Google вернул событие без ссылки, перечитка — уже с ней
        req = orig(**kw)
        return _Req(lambda: {**req.execute(), "id": "own1", "hangoutLink": None})
    owner.insert = insert
    ev = await gcal.create_event("x", agenda_stub.NOW)
    assert ev["meet_link"] == "https://meet.google.com/later"


@pytest.mark.asyncio
async def test_lead_added_as_guest_with_invite(oauth, monkeypatch):
    tmp, _ = oauth
    _with_token(tmp)
    owner, sa = _clients(monkeypatch)
    owner.store["own1"] = {"id": "own1", "attendees": [{"email": "otro@ejemplo.com"}]}
    assert await gcal.add_attendee("own1", "carlos.prueba@ejemplo.com") is True
    name, kw = owner.calls[-1]
    assert name == "patch" and kw["sendUpdates"] == "all"
    assert kw["body"]["attendees"] == [{"email": "otro@ejemplo.com"}, {"email": "carlos.prueba@ejemplo.com"}]
    assert not sa.calls


@pytest.mark.asyncio
async def test_without_token_service_account_no_meet(oauth, monkeypatch):
    owner, sa = _clients(monkeypatch)
    assert gcal.meet_enabled() is False
    ev = await gcal.create_event("x", agenda_stub.NOW)
    assert ev["meet_link"] is None and ev["event_id"] == "sa1" and not owner.calls
    assert "conferenceData" not in sa.calls[0][1]["body"]
    assert await gcal.add_attendee("sa1", "carlos.prueba@ejemplo.com") is False


def test_meet_flag_off_means_no_meet(oauth, monkeypatch):
    tmp, _ = oauth
    _with_token(tmp)
    monkeypatch.setattr(settings, "google_meet_enabled", False)
    assert gcal.meet_enabled() is False


# ───────────────────────── отзыв токена → сервисный аккаунт, алерт раз в сутки ─────────────────────────

@pytest.mark.asyncio
async def test_revoked_token_falls_back_and_alerts_once_a_day(oauth, monkeypatch):
    tmp, tg = oauth
    _with_token(tmp)
    owner, sa = _clients(monkeypatch, owner_error=RefreshError("invalid_grant: Token has been expired or revoked."))
    ev = await gcal.create_event("Videollamada MatchMatch — Carlos [Аня]", agenda_stub.NOW, "d", "3")
    assert ev["meet_link"] is None and ev["event_id"] == "sa1"
    assert sa.calls[0][1]["body"]["summary"] == "Videollamada MatchMatch — Carlos [Аня]"
    assert tg.await_count == 1 and tg.call_args.args[2] == google_oauth.ALERT_TEXT
    assert tg.call_args.args[1] == settings.tg_alerts_chat_id
    assert gcal.meet_enabled() is False                    # дальше — без попыток от имени Ани

    await gcal.create_event("y", agenda_stub.NOW)
    assert len(owner.calls) == 1 and tg.await_count == 1

    gcal.reset_owner()                                     # как после рестарта: снова пробует, алерта нет (сутки)
    await gcal.create_event("z", agenda_stub.NOW)
    assert len(owner.calls) == 2 and tg.await_count == 1

    real = time.time
    monkeypatch.setattr(google_oauth.time, "time", lambda: real() + 24 * 3600 + 1)
    gcal.reset_owner()
    await gcal.create_event("w", agenda_stub.NOW)
    assert tg.await_count == 2


@pytest.mark.asyncio
async def test_http_401_counts_as_lost_access(oauth, monkeypatch):
    tmp, tg = oauth
    _with_token(tmp)

    class E401(Exception):
        resp = type("R", (), {"status": 401})()
    owner, sa = _clients(monkeypatch, owner_error=E401())
    assert await gcal.add_attendee("ev1", "carlos.prueba@ejemplo.com") is False
    assert tg.await_count == 1 and not sa.calls


@pytest.mark.asyncio
async def test_other_google_error_no_alert_event_without_meet(oauth, monkeypatch):
    tmp, tg = oauth
    _with_token(tmp)
    owner, sa = _clients(monkeypatch, owner_error=RuntimeError("500 backendError"))
    ev = await gcal.create_event("x", agenda_stub.NOW)
    assert ev["meet_link"] is None and sa.calls and not tg.called
    assert gcal.meet_enabled() is True                     # токен рабочий — следующая запись снова с Meet


@pytest.mark.asyncio
async def test_reschedule_and_cancel_notify_guests(oauth, monkeypatch):
    tmp, _ = oauth
    _with_token(tmp)
    owner, sa = _clients(monkeypatch)
    await gcal.patch_event("own1", agenda_stub.NOW, summary="s", calendar_id=CAL)
    await gcal.cancel_event("own1", CAL)
    assert [(n, kw["sendUpdates"]) for n, kw in owner.calls] == [("patch", "all"), ("delete", "all")]
    assert not sa.calls


# ───────────────────────── данные звонка лиду, пометка тестовых номеров ─────────────────────────

def _oferta(d):
    ya_saludo(d)
    d._add("anna", agenda.INVITA_EVENTO)
    d._add("anna", agenda.oferta_texto(agenda_stub.NOW.replace(day=27), "evento"))


@pytest.mark.asyncio
async def test_after_email_lead_gets_call_details_with_meet(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True})
    agenda_stub.Calendario.ultimo.meet = True
    _oferta(d)
    await d.say("sí")
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    assert all_text(res) == ["Te dejo los datos de la videollamada: martes 27 de octubre, 9:00 AM (hora de CDMX). "
                             "Link: https://meet.google.com/abc-defg-001"]
    assert agenda_stub.Calendario.ultimo.attendees == [("ev1", "carlos.prueba@ejemplo.com")]


@pytest.mark.asyncio
async def test_after_email_token_lost_lead_gets_link_later(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True})
    _oferta(d)
    await d.say("sí")
    res = await d.say("Carlos Pérez, carlos.prueba@ejemplo.com")
    assert all_text(res) == [agenda.LINK_LUEGO] == ["Listo, en un ratito te mando el link 🤍"]


@pytest.mark.asyncio
async def test_test_numbers_marked_in_title(monkeypatch):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True})
    monkeypatch.setattr(settings, "silent_bypass_phones", d.lead["phone"].removeprefix("wa_"))
    _oferta(d)
    await d.say("sí")
    summary = agenda_stub.Calendario.ultimo.created[0][0]
    assert summary.startswith("ТЕСТ, не звонить — ") and summary.endswith(" + Slavic Latino Night")


def test_real_lead_not_marked(monkeypatch):
    monkeypatch.setattr(settings, "silent_bypass_phones", "79635708880,525525098289,79150981866")
    assert booking._es_prueba("wa_79635708880") and booking._es_prueba("wa_5215525098289")
    assert booking._es_prueba("wa_79150981866")
    assert not booking._es_prueba("wa_5215512345678") and not booking._es_prueba(None)


# ───────────────────────── страница входа ─────────────────────────

def _app():
    app = FastAPI()
    app.include_router(google_oauth.router)
    return TestClient(app)


def test_start_redirects_to_google_with_right_params(oauth):
    tmp, _ = oauth
    link = google_oauth.new_link()
    assert link.startswith("https://2-26-71-254.sslip.io/oauth/google/start?s=")
    assert stat.S_IMODE(os.stat(tmp / "google-oauth-state.json").st_mode) == 0o600
    r = _app().get(link.split("sslip.io")[1], follow_redirects=False)
    assert r.status_code == 302
    loc = r.headers["location"]
    for part in ("scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fcalendar.events", "access_type=offline",
                 "prompt=consent", "login_hint=anna.vorobeva.podcast%40gmail.com", "code_challenge_method=S256",
                 "redirect_uri=https%3A%2F%2F2-26-71-254.sslip.io%2Foauth%2Fgoogle%2Fcallback"):
        assert part in loc
    assert "sekret" not in loc


def test_start_with_wrong_or_expired_state(oauth, monkeypatch):
    google_oauth.new_link()
    assert _app().get("/oauth/google/start?s=nope", follow_redirects=False).status_code == 400
    real = time.time
    monkeypatch.setattr(google_oauth.time, "time", lambda: real() + google_oauth.LINK_TTL_SEC + 1)
    s = json.loads((oauth[0] / "google-oauth-state.json").read_text())["state"]
    assert _app().get(f"/oauth/google/start?s={s}", follow_redirects=False).status_code == 400


def test_callback_saves_token_and_says_done(oauth, monkeypatch):
    tmp, tg = oauth
    google_oauth.new_link()
    s = json.loads((tmp / "google-oauth-state.json").read_text())["state"]
    monkeypatch.setattr(google_oauth, "_exchange", AsyncMock(return_value={
        "refresh_token": "rt-new", "scope": google_oauth.SCOPE, "access_token": "at"}))
    monkeypatch.setattr(google_oauth, "_check_calendar_sync", lambda rt: "owner")
    monkeypatch.setattr(gcal, "_owner_broken", True)
    r = _app().get(f"/oauth/google/callback?state={s}&code=c1")
    assert r.status_code == 200 and "Готово, можно закрыть" in r.text
    tok = tmp / "google-oauth-token.json"
    assert json.loads(tok.read_text())["refresh_token"] == "rt-new"
    assert stat.S_IMODE(os.stat(tok).st_mode) == 0o600
    assert not (tmp / "google-oauth-state.json").exists()          # ссылка одноразовая
    assert gcal._owner_broken is False and gcal.meet_enabled() is True
    assert _app().get(f"/oauth/google/callback?state={s}&code=c1").status_code == 400
    assert not tg.called


def test_callback_denied_or_wrong_account(oauth, monkeypatch):
    tmp, _ = oauth
    google_oauth.new_link()
    s = json.loads((tmp / "google-oauth-state.json").read_text())["state"]
    r = _app().get(f"/oauth/google/callback?state={s}&error=access_denied")
    assert r.status_code == 400 and "Разрешить" in r.text
    monkeypatch.setattr(google_oauth, "_exchange", AsyncMock(return_value={"refresh_token": "rt",
                                                                            "scope": google_oauth.SCOPE}))

    def no_access(rt):
        raise RuntimeError("нет права менять календарь")
    monkeypatch.setattr(google_oauth, "_check_calendar_sync", no_access)
    r = _app().get(f"/oauth/google/callback?state={s}&code=c")
    assert r.status_code == 400 and "Не получилось" in r.text
    assert not (tmp / "google-oauth-token.json").exists()
    assert (tmp / "google-oauth-state.json").exists()               # можно попробовать ещё раз


def test_credentials_from_files(oauth):
    tmp, _ = oauth
    assert google_oauth.load_credentials() is None
    _with_token(tmp)
    c = google_oauth.load_credentials()
    assert c.refresh_token == "rt" and c.client_id == CLIENT["web"]["client_id"]
    assert list(c.scopes) == [google_oauth.SCOPE]


# ───────────────────────── ревью 2026-10-28 ─────────────────────────

@pytest.mark.asyncio
async def test_temporary_google_error_on_refresh_keeps_meet(oauth, monkeypatch):
    tmp, tg = oauth
    _with_token(tmp)
    err = RefreshError("temporarily_unavailable", retryable=True)
    owner, sa = _clients(monkeypatch, owner_error=err)
    ev = await gcal.create_event("x", agenda_stub.NOW)
    assert ev["event_id"] == "sa1" and not tg.called and gcal.meet_enabled() is True


@pytest.mark.asyncio
async def test_no_duplicate_when_reread_fails_after_insert(oauth, monkeypatch):
    tmp, tg = oauth
    _with_token(tmp)
    owner, sa = _clients(monkeypatch, meet=False)

    def get(**kw):
        def boom():
            raise TimeoutError("timeout")
        return _Req(boom)
    owner.get = get
    ev = await gcal.create_event("x", agenda_stub.NOW)
    assert ev["event_id"] == "own1" and ev["meet_link"] is None and not sa.calls


@pytest.mark.asyncio
async def test_old_request_failure_does_not_break_fresh_token(oauth, monkeypatch):
    tmp, tg = oauth
    _with_token(tmp)
    owner, sa = _clients(monkeypatch)
    orig = owner.insert

    def insert(**kw):          # пока шёл запрос со старым токеном, Аня вошла заново
        def run():
            gcal.reset_owner()
            raise RefreshError("invalid_grant")
        return _Req(run)
    owner.insert = insert
    ev = await gcal.create_event("x", agenda_stub.NOW)
    assert ev["event_id"] == "sa1" and not tg.called and gcal.meet_enabled() is True
    owner.insert = orig


@pytest.mark.asyncio
async def test_broken_token_file_alerts(oauth, monkeypatch):
    tmp, tg = oauth
    (tmp / "google-oauth-token.json").write_text("{")
    monkeypatch.setattr(gcal, "_ensure_clients", lambda: None)
    sa = _Events("sa")
    monkeypatch.setattr(gcal, "_calendar", _Cal(sa))
    ev = await gcal.create_event("x", agenda_stub.NOW)
    assert ev["event_id"] == "sa1" and tg.await_count == 1


@pytest.mark.asyncio
async def test_alert_not_delivered_retries_next_time(oauth, monkeypatch):
    tmp, tg = oauth
    tg.return_value = False
    await google_oauth.alert_access_lost("RefreshError")
    assert not (tmp / "google-oauth-alert.txt").exists()
    tg.return_value = True
    await google_oauth.alert_access_lost("RefreshError")
    await google_oauth.alert_access_lost("RefreshError")
    assert tg.await_count == 2


def test_non_ascii_state_is_dead_link(oauth):
    google_oauth.new_link()
    assert _app().get("/oauth/google/start?s=é", follow_redirects=False).status_code == 400


@pytest.mark.asyncio
async def test_reschedule_returns_meet_link(oauth, monkeypatch):
    tmp, _ = oauth
    _with_token(tmp)
    owner, sa = _clients(monkeypatch)
    owner.patch = lambda **kw: _Req(lambda: {"id": kw["eventId"], "hangoutLink": "https://meet.google.com/x"})
    ev = await gcal.patch_event("own1", agenda_stub.NOW, calendar_id=CAL)
    assert ev["meet_link"] == "https://meet.google.com/x" and not sa.calls


@pytest.mark.asyncio
async def test_flag_off_patch_and_cancel_by_service_account(oauth, monkeypatch):
    tmp, _ = oauth
    _with_token(tmp)
    monkeypatch.setattr(settings, "google_meet_enabled", False)
    owner, sa = _clients(monkeypatch)
    await gcal.patch_event("e1", agenda_stub.NOW, calendar_id=CAL)
    await gcal.cancel_event("e1", CAL)
    assert not owner.calls and [n for n, _ in sa.calls] == ["patch", "delete"]
