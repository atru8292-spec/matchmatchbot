"""Факты ивента 13 января: оплата переводом/OXXO, без «boleto por correo», без масок (2026-12-11)."""
from scripts.patch_event_facts_2027_01 import CAMBIOS, plan


def _estado(i):
    return {rid: {f: v[i] for f, v in campos.items()} for rid, campos in CAMBIOS.items()}


def test_apply_revert_idempotent():
    antes, despues = _estado(0), _estado(1)
    ch, err = plan(antes, revert=False)
    assert not err and ch == despues
    assert plan(despues, revert=False) == ({}, [])
    ch, err = plan(despues, revert=True)
    assert not err and ch == antes


def test_refuses_unexpected_text():
    antes = _estado(0)
    antes["event_bought"]["contenido_es"] = "otro"
    assert plan(antes, revert=False)[1]


def test_new_texts_are_safe():
    despues = _estado(1)
    textos = " ".join(str(v.get("contenido_es", "")) for v in despues.values()).lower()
    assert "correo" not in textos.replace("no llega boleto por correo", "")
    assert "máscara" not in textos and "clabe" not in textos and "perfil" not in textos
    assert despues["event_halloween"]["activo"] is False
