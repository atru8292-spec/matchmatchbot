"""Ивент в другом городе и ивент без темы (решения владелицы 2026-11-26).

Ивент 9 декабря в Канкуне: в приветствии №1 «próximo evento en CDMX» → «en Cancún» (город —
последняя часть event_address). Темы нет: пустая event_theme_phrase = без фразы (раньше подставлялись «máscaras»).
"""
from __future__ import annotations

from datetime import date

import pytest

import ai_conversation as rag

REC = {"contenido_es": (
    "¡Hola! 🤍\n\n"
    "Soy Anna, fundadora de Match Match Agency. Cuéntame qué estás buscando. O, si prefieres algo más "
    "espontáneo, tenemos nuestro próximo evento en CDMX, donde vas a poder conocer en persona a varias "
    "mujeres solteras que también están buscando una relación seria.\n\n"
    "La idea no es que conozcas a muchas mujeres, sino que conozcas a las correctas. ❤️")}

# дата заведомо в будущем — ивент «действующий» при любом сегодня
BASE = {"event_active": "1", "event_date": "2099-12-09"}


def _evento(settings: dict) -> str:
    return rag.greeting_hola_bubbles(REC, settings)[1]


def test_city_replaces_cdmx():
    t = _evento({**BASE, "event_address": "Cancún", "event_theme_phrase": ""})
    assert "tenemos nuestro próximo evento en Cancún, donde" in t
    assert "CDMX" not in t


def test_no_city_keeps_cdmx_verbatim():
    t = _evento({**BASE, "event_theme_phrase": ""})
    assert "próximo evento en CDMX" in t


def test_blank_city_keeps_cdmx():
    assert "próximo evento en CDMX" in _evento({**BASE, "event_address": "   "})


def test_empty_theme_adds_nothing():
    t = _evento({**BASE, "event_address": "Cancún", "event_theme_phrase": ""})
    assert t.endswith("una relación seria.")
    assert rag.HALLOWEEN_PHRASE not in t and "máscaras" not in t


def test_missing_theme_key_adds_nothing():
    t = _evento(dict(BASE))
    assert t.endswith("una relación seria.") and "máscaras" not in t


def test_theme_from_settings_still_added():
    t = _evento({**BASE, "event_address": "Cancún", "event_theme_phrase": "Noche de gala ✨"})
    assert t.endswith("una relación seria. Noche de gala ✨") and "Cancún" in t


def test_other_bubbles_verbatim():
    out = rag.greeting_hola_bubbles(REC, {**BASE, "event_address": "Cancún"})
    parts = REC["contenido_es"].split("\n\n")
    assert out[0] == parts[0] and out[2] == parts[2] and len(out) == 3


def test_past_event_drops_sentence_regardless_of_city():
    out = rag.greeting_hola_bubbles(REC, {"event_active": "1", "event_date": "2000-01-01",
                                          "event_address": "Cancún"})
    joined = " ".join(out)
    assert "evento" not in joined and "Cancún" not in joined


def test_city_from_address_last_part():
    assert rag.event_city({"event_address": "Zona Hotelera, Cancún"}) == "Cancún"
    t = _evento({**BASE, "event_address": "Hotel X, Zona Hotelera, Cancún"})
    assert "próximo evento en Cancún, donde" in t


@pytest.mark.parametrize("address", ["Cancún, Q. Roo", "Hotel X, Cancun, 77500", "CANCÚN"])
def test_cancun_recognized_anywhere(address):
    assert rag.event_city({"event_address": address}) == "Cancún"


@pytest.mark.parametrize("address", ["Polanco, CDMX, México", "Polanco, Ciudad de México",
                                     "Av. Presidente Masaryk 123", "", "Polanco, Q. Roo"])
def test_unknown_address_keeps_cdmx(address):
    assert rag.event_city({"event_address": address}) == ""
    assert "próximo evento en CDMX" in _evento({**BASE, "event_address": address})


def test_cdmx_address_keeps_text():
    assert rag.event_city({"event_address": "Polanco, CDMX"}) == ""
    assert rag.event_city({"event_address": "Polanco, cdmx"}) == ""
    assert "próximo evento en CDMX" in _evento({**BASE, "event_address": "Polanco, CDMX"})


# ───────── патч фактов базы знаний (scripts/patch_event_cancun_2026_12) ─────────

from scripts import patch_event_cancun_2026_12 as patch  # noqa: E402

CDMX = {fid: cdmx for fid, (cdmx, _) in patch.FACTS.items()}
CANCUN = {fid: cancun for fid, (_, cancun) in patch.FACTS.items()}
NOV = {rid: (f"texto {rid}", patch.NOV_18, None) for rid in patch.RENEW}       # привязаны к 18.11
PERM = {rid: (f"texto {rid}", None, None) for rid in patch.RENEW}              # постоянные


def test_patch_applies_all_four():
    changes, errors = patch.plan({**CDMX, **NOV}, revert=False)
    assert errors == [] and changes == {**CANCUN, **PERM}


def test_patch_idempotent():
    assert patch.plan({**CANCUN, **PERM}, revert=False) == ({}, [])


def test_patch_revert_restores_text_valid_to_and_updated_by():
    changes, errors = patch.plan({**CANCUN, **PERM}, revert=True)
    assert errors == [] and changes == CDMX          # постоянные факты откат не трогает
    assert changes["event_women_profile"][1] == date(2026, 11, 18)
    assert all(v[2] is None for v in changes.values())


def test_patch_refuses_unexpected_text():
    changes, errors = patch.plan({**CDMX, **NOV, "event_city": ("otro texto", None, None)}, revert=False)
    assert errors and "event_city" in errors[0] and "event_city" not in changes


def test_patch_refuses_unexpected_valid_to():
    cur = {**CDMX, **NOV, "event_city": (CDMX["event_city"][0], date(2026, 1, 1), None)}
    assert patch.plan(cur, revert=False)[1]


def test_patch_ignores_updated_by_when_matching():
    cur = {**CDMX, **NOV, "event_city": (CDMX["event_city"][0], None, "someone")}
    changes, errors = patch.plan(cur, revert=False)
    assert errors == [] and "event_city" in changes


def test_patch_missing_record_is_error():
    cur = {**CDMX, **NOV}
    cur.pop("event_frequency")
    assert patch.plan(cur, revert=False)[1] == ["event_frequency: записи нет"]


def test_renew_keeps_text_and_updated_by():
    cur = {**CDMX, **NOV, "event_what": ("Es una noche para conocer…", patch.NOV_18, "anna")}
    changes, _ = patch.plan(cur, revert=False)
    assert changes["event_what"] == ("Es una noche para conocer…", None, "anna")


def test_renew_unexpected_valid_to_is_error():
    cur = {**CDMX, **NOV, "event_name": ("x", date(2026, 1, 1), None)}
    assert any("event_name" in e for e in patch.plan(cur, revert=False)[1])


def test_halloween_specific_not_renewed():
    for rid in ("event_halloween", "event_costume_optional", "event_number_30", "event_presale_until"):
        assert rid not in patch.RENEW


def test_cancun_facts_expire_on_event_day():
    assert all(v[1] == patch.EVENT_DAY == date(2026, 12, 9) for v in CANCUN.values())
    assert all(v[2] == patch.UPDATED_BY for v in CANCUN.values())


def test_cancun_facts_no_city_for_women():
    for fid in ("event_women_profile", "event_women_location"):
        assert not any(w in CANCUN[fid][0] for w in ("CDMX", "Ciudad", "México", "Cancún"))
    assert "enero en CDMX" in CANCUN["event_city"][0] and "Cancún" in CANCUN["event_city"][0]


def test_ambos_primero_no_city_for_women():
    import interes
    assert not any("viven en CDMX" in b for b in interes.AMBOS_PRIMERO)
