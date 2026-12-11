"""«Hasta 40 mujeres» везде, где бот называет число женщин на ивенте (2026-12-11)."""
import guion_evento
from scripts.patch_hasta_40_2026_12_11 import CAMBIOS, plan


def test_apply_revert_idempotent():
    antes = {k: f"x {old} y" for k, (old, new) in CAMBIOS.items()}
    ch, err = plan(antes, revert=False)
    assert not err and all("hasta 40" in v and "30 mujeres" not in v for v in ch.values())
    assert plan({k: v for k, v in ch.items()}, revert=False) == ({}, [])
    back, err = plan(ch, revert=True)
    assert not err and back == antes


def test_card_description_says_up_to_40():
    assert "hasta 40 mujeres" in guion_evento.DESCRIPCION and "30 mujeres" not in guion_evento.DESCRIPCION
