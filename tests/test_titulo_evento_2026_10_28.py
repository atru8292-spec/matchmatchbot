"""Название и описание события звонка — их видит лид в письме-приглашении (решение владелицы 2026-10-28): как у Ани,
«{Имя} + Slavic Latino Night» / «{Имя} + MatchMatch», без номера, «lead», русского; внутреннее — в
extendedProperties.private (гости не видят). Календарь и модель — заглушки."""
from __future__ import annotations

import re

import pytest

import agenda
import booking
import gcal
from config import settings
from tests import agenda_stub
from tests.test_agente_2026_10_26 import EVENTO, dialogo, en_agencia, ya_saludo
from tests.test_rag_e2e import all_text

CUANDO = agenda_stub.NOW.replace(day=27)
REAL = "wa_5215512345678"


@pytest.fixture(autouse=True)
def pruebas(monkeypatch):
    monkeypatch.setattr(settings, "silent_bypass_phones", "79635708880,525525098289,79150981866")


def _interno(texto: str) -> bool:
    """Внутреннее в тексте для лида: цифры телефона, «lead», кириллица, «[Имя]»."""
    return bool(re.search(r"\d{4}|lead|[А-Яа-яЁё]|\[", texto, re.IGNORECASE))


@pytest.mark.parametrize("nombre,evento,titulo", [
    ("Carlos Pérez", True, "Carlos Pérez + Slavic Latino Night"),
    ("Carlos Pérez", False, "Carlos Pérez + MatchMatch Agency"),
    (None, True, "Videollamada + Slavic Latino Night"),
    ("", False, "Videollamada + MatchMatch Agency"),
    ("  carlos   pérez ", False, "Carlos Pérez + MatchMatch Agency"),
    ("carlos.prueba@ejemplo.com", True, "Videollamada + Slavic Latino Night"),
    ("5512345678", False, "Videollamada + MatchMatch Agency"),
])
def test_title_like_anna(nombre, evento, titulo):
    assert booking.titulo_evento(nombre, evento, REAL) == titulo and not _interno(titulo)


@pytest.mark.parametrize("phone", ["wa_79635708880", "wa_5215525098289", "wa_79150981866"])
def test_test_numbers_keep_mark(phone):
    assert booking.titulo_evento("Carlos", True, phone) == "ТЕСТ, не звонить — Carlos + Slavic Latino Night"
    assert booking.titulo_evento(None, False, phone) == "ТЕСТ, не звонить — Videollamada + MatchMatch Agency"


def test_description_clean():
    assert booking.DESCRIPCION == "Videollamada con Anna, MatchMatch" and not _interno(booking.DESCRIPCION)


def test_private_properties_hold_internal():
    p = booking.propiedades_privadas(REAL, True, "Рита")
    assert p == {"mm_assignee": "Рита", "mm_tipo": "evento", "mm_phone": REAL}


def _evento(monkeypatch, lead_extra=None):
    d, g = dialogo(monkeypatch, {**EVENTO, "age": 40, "profession": "ingeniero", "photo_received": True,
                                 **(lead_extra or {})})
    ya_saludo(d)
    d._add("anna", agenda.INVITA_EVENTO)
    d._add("anna", agenda.oferta_texto(CUANDO, "evento"))
    return d


@pytest.mark.asyncio
async def test_event_booking_title_description_private(monkeypatch):
    d = _evento(monkeypatch, {"name": "Raúl"})
    monkeypatch.setattr(settings, "silent_bypass_phones", "")
    await d.say("sí")
    cal = agenda_stub.Calendario.ultimo
    assert cal.created[0][0] == "Raúl + Slavic Latino Night"
    assert cal.descriptions == ["Videollamada con Anna, MatchMatch"]
    assert cal.privates[0]["mm_tipo"] == "evento" and cal.privates[0]["mm_phone"] == d.lead["phone"]
    assert cal.privates[0]["mm_assignee"] in ("Аня", "Мила", "Рита")


@pytest.mark.asyncio
async def test_agency_booking_title_without_name(monkeypatch):
    d, g = dialogo(monkeypatch)
    monkeypatch.setattr(settings, "silent_bypass_phones", "")
    d.lead["name"] = None
    en_agencia(d, invitado=True)
    d._add("anna", agenda.oferta_texto(CUANDO))
    await d.say("sí")
    cal = agenda_stub.Calendario.ultimo
    assert cal.created[0][0] == "Videollamada + MatchMatch Agency" and cal.privates[0]["mm_tipo"] == "agencia"


@pytest.mark.asyncio
async def test_invite_uses_full_name_from_email_answer(monkeypatch):
    d = _evento(monkeypatch, {"name": "Carlos"})
    monkeypatch.setattr(settings, "silent_bypass_phones", "")
    agenda_stub.Calendario.ultimo.meet = True
    await d.say("sí")
    await d.say("Carlos Pérez Gómez, carlos.prueba@ejemplo.com")
    cal = agenda_stub.Calendario.ultimo
    assert cal.attendees == [("ev1", "carlos.prueba@ejemplo.com")]
    assert cal.invite_titles == ["Carlos Pérez Gómez + Slavic Latino Night"]


# ───────────────────────── занятость слота: по приватному свойству, старые — по «[Имя]» ─────────────────────────

class _List:
    def __init__(self, items):
        self.items = items

    def events(self):
        return self

    def list(self, **kw):
        class R:
            def execute(s):
                return {"items": self.items}
        return R()


def test_slot_taken_by_private_assignee_and_legacy_title(monkeypatch):
    monkeypatch.setattr(gcal, "_ensure_clients", lambda: None)
    monkeypatch.setattr(gcal, "_calendar", _List([
        {"summary": "Carlos + Slavic Latino Night", "extendedProperties": {"private": {"mm_assignee": "Рита"}}},
        {"summary": "Videollamada MatchMatch — Pedro [Аня]"},                     # событие до 2026-10-28
        {"summary": "Luis + MatchMatch", "status": "cancelled",
         "extendedProperties": {"private": {"mm_assignee": "Мила"}}},
    ]))
    assert gcal._slot_taken_names_sync(agenda_stub.NOW, agenda_stub.NOW) == {"Рита", "Аня"}


def test_create_and_patch_send_private_and_clean_body(monkeypatch):
    sent = []

    class Ev:
        def insert(self, **kw):
            sent.append(("insert", kw["body"]))
            return type("R", (), {"execute": lambda s: {"id": "e1", **kw["body"]}})()

        def patch(self, **kw):
            sent.append(("patch", kw["body"]))
            return type("R", (), {"execute": lambda s: {"id": "e1", **kw["body"]}})()

    monkeypatch.setattr(settings, "google_meet_enabled", False)
    monkeypatch.setattr(gcal, "_ensure_clients", lambda: None)
    monkeypatch.setattr(gcal, "_calendar", type("C", (), {"events": lambda s: Ev()})())
    priv = booking.propiedades_privadas(REAL, False, "Аня")
    gcal._create_event_sync("Carlos + MatchMatch", agenda_stub.NOW, booking.DESCRIPCION, "3", 30, priv)
    gcal._patch_event_sync("e1", agenda_stub.NOW, "Carlos + MatchMatch", "3", 30, "cal", priv)
    for _, body in sent:
        assert body["extendedProperties"] == {"private": priv}
        assert not _interno(body["summary"]) and not _interno(body.get("description", ""))
