"""Заглушка Google Календаря и БД для тестов записи на звонок (agenda, 2026-10-26).

Сети нет: gcal.slot_taken_names / create_event / patch_event — в памяти, запись брони
(db.set_videocall_booking) обновляет лида диалога, как это сделала бы БД."""
from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock

import agenda
import db
import gcal

# понедельник 26 октября 2026, 9:00 по Мехико
NOW = datetime(2026, 10, 26, 9, 0, tzinfo=agenda.CDMX)


class _Conn:
    async def execute(self, q, *a):
        return None

    def transaction(self):
        return _Ctx()


class _Ctx:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *a):
        return False


class _Pool:
    def acquire(self):
        return _Acq()


class _Acq:
    async def __aenter__(self):
        return _Conn()

    async def __aexit__(self, *a):
        return False


class Calendario:
    """Календарь в памяти: busy — {datetime: {"Аня", ...}} занятые слоты; error — Google падает.
    Calendario.ultimo — последний созданный (dialogo() в тестах его не возвращает)."""
    ultimo: "Calendario | None" = None

    def __init__(self, monkeypatch, lead: dict | None = None, now: datetime = NOW,
                 configured: bool = True):
        Calendario.ultimo = self
        self.lead = lead
        self.busy: dict[datetime, set[str]] = {}
        self.error = False
        self.created: list[tuple[str, datetime]] = []
        self.minutes: list[int] = []          # длительность созданных событий (ивент — 15)
        self.meet = False                     # календарь создаёт ссылку Meet (google_meet_enabled)
        self.attendees: list[tuple[str, str]] = []
        self.deleted: set[str] = set()        # события, удалённые из календаря
        self.patched: list[tuple[str, datetime]] = []
        self.patched_in: list[str | None] = []    # в каком календаре переносили (calendar_id брони)
        self.descriptions: list[str] = []         # описания созданных событий (их видит лид)
        self.privates: list[dict | None] = []     # extendedProperties.private созданных событий
        self.invite_titles: list[str | None] = [] # название, с которым звали лида в гости
        self.calendar = "anna.vorobeva.podcast@gmail.com"   # текущий календарь броней
        self.saved: list[dict] = []
        monkeypatch.setattr(agenda, "ahora", lambda: now)
        monkeypatch.setattr(gcal, "is_configured", lambda: configured)
        monkeypatch.setattr(db, "_get_pool", lambda: _Pool())

        async def taken(start, end):
            if self.error:
                raise RuntimeError("google caído")
            return set(self.busy.get(start, set()))

        async def create(summary, start, description="", color_id=None, minutes=gcal.DURATION_MIN, private=None):
            if self.error:
                raise RuntimeError("google caído")
            self.created.append((summary, start))
            self.descriptions.append(description)
            self.privates.append(private)
            self.minutes.append(minutes)
            n = len(self.created)
            return {"event_id": f"ev{n}", "html_link": "https://calendar.google.com/x",
                    "meet_link": f"https://meet.google.com/abc-defg-{n:03d}" if self.meet else None,
                    "calendar_id": self.calendar}

        async def patch(event_id, start, summary=None, color_id=None, minutes=gcal.DURATION_MIN, calendar_id=None,
                        private=None):
            if self.error:
                raise RuntimeError("google caído")
            self.patched.append((event_id, start))
            self.patched_in.append(calendar_id)
            return {"event_id": event_id, "html_link": "https://calendar.google.com/x",
                    "meet_link": f"https://meet.google.com/abc-defg-{event_id}" if self.meet else None,
                    "calendar_id": calendar_id or self.calendar}

        async def save(phone, when, event_id, link, assignee=None, conn=None, meet=None, calendar=None, tipo=None):
            self.saved.append({"when": when, "event_id": event_id, "assignee": assignee, "meet": meet,
                               "calendar": calendar, "tipo": tipo})
            if self.lead is not None:
                self.lead.update(videocall_at=when, videocall_event_id=event_id, calendar_link=link)
                extra = dict(self.lead.get("extra_data") or {})
                extra["videocall_assignee"] = assignee
                if meet:
                    extra["videocall_meet"] = meet
                if calendar:
                    extra["videocall_calendar"] = calendar
                if tipo:
                    extra["videocall_tipo"] = tipo
                self.lead["extra_data"] = extra

        async def attendee(event_id, email, calendar_id=None, summary=None):
            self.attendees.append((event_id, email))
            self.invite_titles.append(summary)

        async def active(event_id, calendar_id=None):
            if self.error:
                raise RuntimeError("google caído")
            return event_id not in self.deleted

        monkeypatch.setattr(gcal, "meet_enabled", lambda: self.meet)
        monkeypatch.setattr(gcal, "add_attendee", attendee)
        monkeypatch.setattr(gcal, "event_active", active)

        monkeypatch.setattr(gcal, "slot_taken_names", taken)
        monkeypatch.setattr(gcal, "create_event", create)
        monkeypatch.setattr(gcal, "patch_event", patch)
        monkeypatch.setattr(db, "set_videocall_booking", AsyncMock(side_effect=save))
