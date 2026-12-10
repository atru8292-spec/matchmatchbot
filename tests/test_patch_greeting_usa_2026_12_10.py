"""Патч приветствия: «en México» → «en México y Estados Unidos» (2026-12-10)."""
from scripts.patch_greeting_usa_2026_12_10 import NEW, OLD, plan

CUR = ("Hola! Somos Match Match Agency.\n\nEn tres años hemos creado la mayor base de datos de "
       "mujeres eslavas solteras en México y hemos formado más de 200 parejas felices.")


def test_applies_and_reverts():
    new, err = plan(CUR, revert=False)
    assert err is None and "en México y Estados Unidos, y hemos formado" in new and OLD not in new
    back, err = plan(new, revert=True)
    assert err is None and back == CUR


def test_already_applied_and_missing():
    assert plan(CUR.replace(OLD, NEW), revert=False) == (None, None)
    assert plan("otro texto", revert=False)[1] is not None
    assert plan(None, revert=False)[1] is not None
