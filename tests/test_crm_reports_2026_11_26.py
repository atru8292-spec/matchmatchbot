"""CRM: отчёт за месяц (2026-11-26)."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from crm_reports_api import build_report, month_bounds

CDMX = ZoneInfo("America/Mexico_City")


def test_month_bounds():
    s, e, label = month_bounds("2026-12")
    assert (s.month, e.year, e.month, label) == (12, 2027, 1, "2026-12")
    assert month_bounds(None, datetime(2026, 1, 15, tzinfo=CDMX))[2] == "2026-01"
    with pytest.raises(HTTPException):
        month_bounds("ноябрь")


def test_build_report():
    raw = {"leads": {"total": 40, "telegram": 6},
           "reached": {"qualified": 12, "pitched": 9, "videocall_set": 5, "client_agency": 2, "event_attended": 1, "lost": 3},
           "calls": {"bought": 2, "not_bought": 1, "thinking": 1, "no_show": 1, "none": 2},
           "by_manager": [{"name": "Аня", "calls": 4, "bought": 2}],
           "reasons": [{"reason": "дорого", "n": 2}], "amount": 20000, "days_to_buy": 12.345}
    r = build_report(raw, [{"month": "2026-11", "leads": 40, "bought": 3}], "2026-11")
    assert r["leads"] == {"total": 40, "whatsapp": 34, "telegram": 6}
    f = {x["key"]: x["value"] for x in r["funnel"]}
    assert f == {"leads": 40, "qualified": 12, "pitched": 9, "call": 5, "held": 4, "bought": 3}
    assert r["calls"]["no_show"] == 1 and r["notBought"] == 3 and r["amount"] == 20000.0
    assert r["avgDaysToBuy"] == 12.3 and r["reasons"] == [{"reason": "дорого", "count": 2}]
    assert r["byManager"][0] == {"name": "Аня", "calls": 4, "bought": 2}


def test_build_report_vacio():
    r = build_report({}, [], "2026-11")
    assert r["leads"]["total"] == 0 and r["avgDaysToBuy"] is None and r["reasons"] == []


def test_comprados_sin_doble_conteo():
    r = build_report({"reached": {"client_agency": 2, "event_attended": 2}, "bought": 3}, [], "2026-11")
    assert {x["key"]: x["value"] for x in r["funnel"]}["bought"] == 3
