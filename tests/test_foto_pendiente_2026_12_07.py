"""Рита 2026-12-07: фото пограничное (Vision manual), алерт с кнопками до нее не дошел, в CRM кнопок не было; чат
вернули боту, и он, не видя фото, просил его снова, да еще «por whatsapp» в Telegram."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import actions
import agente_tools as at
import db
import main
from tests.test_agente_tools_2026_10_31 import AJ

PH = "tg_7421556718"


# ── ожидание проверки ──

def test_foto_pendiente_flag():
    assert actions.foto_pendiente({"extra_data": {"foto_pendiente": {"at": "x"}}})
    assert not actions.foto_pendiente({"extra_data": {"foto_pendiente": {"at": "x"}}, "photo_received": True})
    assert not actions.foto_pendiente({"extra_data": {}})
    assert actions.foto_pendiente({"foto_pendiente": True})


@pytest.fixture
def decide(monkeypatch):
    lead = {"phone": PH, "extra_data": {"foto_pendiente": {"at": "x"}}}
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "clear_foto_pendiente", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "resolve_manual_photos", AsyncMock(return_value=1))
    monkeypatch.setattr(db, "set_auto", AsyncMock())
    monkeypatch.setattr(db, "mark_photo_received", AsyncMock())
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "block_lead", AsyncMock())
    monkeypatch.setattr(db, "get_scenario_title", AsyncMock(return_value="x"))
    monkeypatch.setattr(main, "_run_ai", AsyncMock())
    monkeypatch.setattr(main, "_send_scenario", AsyncMock())
    return lead


async def test_ok_continues_bot(decide):
    assert await actions.decidir_foto(PH, "ok") == "ok"
    db.mark_photo_received.assert_awaited_once_with(PH, True)
    db.resolve_manual_photos.assert_awaited_once_with(PH, "ok")
    assert main._run_ai.await_args.args[2] == "[фото одобрено вручную]"


async def test_other_asks_new_photo(decide):
    assert await actions.decidir_foto(PH, "otra") == "ok"
    main._send_scenario.assert_awaited_once_with(PH, 11)
    db.resolve_manual_photos.assert_awaited_once_with(PH, "retry")


async def test_no_blocks(decide):
    assert await actions.decidir_foto(PH, "no") == "ok"
    db.block_lead.assert_awaited_once()
    main._send_scenario.assert_awaited_once_with(PH, 12)


async def test_double_click_once(decide):
    db.clear_foto_pendiente.return_value = False
    assert await actions.decidir_foto(PH, "ok") == "ya"
    main._run_ai.assert_not_awaited()


async def test_stopped_lead(decide):
    decide["do_not_contact"] = True
    assert await actions.decidir_foto(PH, "ok") == "stop"
    main._run_ai.assert_not_awaited()


def test_crm_endpoint(monkeypatch):
    from mini_auth import require_admin
    main.app.dependency_overrides[require_admin] = lambda: {"id": 7421556718, "username": "rita"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(actions, "decidir_foto", AsyncMock(return_value="ok"))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    try:
        c = TestClient(main.app)
        assert c.post(f"/api/mini/lead/{PH}/photo-review/ok").json() == {"status": "ok"}
        assert c.post(f"/api/mini/lead/{PH}/photo-review/maybe").status_code == 404
        actions.decidir_foto.return_value = "no_lead"
        assert c.post(f"/api/mini/lead/{PH}/photo-review/ok").status_code == 404
    finally:
        main.app.dependency_overrides.clear()


def test_card_flag_from_old_manual_photo():
    import mini_api
    d = mini_api._serialize_lead_detail({"phone": PH}, None, [{"vision_verdict": "manual", "storage_url": "u"}])
    assert d["fotoPendiente"] is True
    d = mini_api._serialize_lead_detail({"phone": PH, "photo_received": True}, None, [{"vision_verdict": "manual"}])
    assert d["fotoPendiente"] is False


# ── Telegram: не «whatsapp» ──

def _t(phone: str) -> at.Turno:
    return at.Turno({"phone": phone, "interest": "agency"}, {"prior": []}, "Ya mandé foto", "servicio", AJ, [], None)


def test_no_whatsapp_in_telegram():
    notas = at.revisar(_t(PH), ["solo necesito que me mandes tus fotos por aqui por whatsapp"], {})
    assert any("WhatsApp" in n for n in notas)
    assert not any("WhatsApp" in n for n in at.revisar(_t(PH), ["me mandas tus fotos por aqui?"], {}))
    assert not any("Telegram, no por WhatsApp" in n
                   for n in at.revisar(_t("wa_5215512345678"), ["te escribo por whatsapp"], {}))


async def test_second_press_does_nothing(decide):
    # первое нажатие уже решило (фото больше не «на проверке») — второе ничего не шлет
    decide["extra_data"] = {}
    db.resolve_manual_photos.return_value = 0
    assert await actions.decidir_foto(PH, "otra") == "ya"
    main._send_scenario.assert_not_awaited()
    db.set_auto.assert_not_awaited()


async def test_bot_failure_reported(decide, monkeypatch):
    import escalation
    main._run_ai.side_effect = RuntimeError("openai")
    err = AsyncMock()
    monkeypatch.setattr(escalation, "notify_error", err)
    assert await actions.decidir_foto(PH, "ok") == "error"
    err.assert_awaited_once()


def test_card_flag_not_for_clients_and_old_photo_only_if_last():
    import mini_api
    m = {"vision_verdict": "manual", "received_at": "2026-12-07 10:00"}
    r = {"vision_verdict": "retry", "received_at": "2026-12-07 11:00"}
    assert mini_api._serialize_lead_detail({"phone": PH}, {"reason": "client"}, [m])["fotoPendiente"] is False
    assert mini_api._serialize_lead_detail({"phone": PH}, None, [m, r])["fotoPendiente"] is False


async def test_lead_writes_while_pending_reminds_team(monkeypatch):
    import escalation
    monkeypatch.setattr(db, "claim_setting", AsyncMock(return_value=True))
    alert = AsyncMock()
    monkeypatch.setattr(escalation, "notify_photo_review", alert)
    await main._recordar_foto(PH, {"phone": PH}, "hola??")
    assert "hola??" in alert.await_args.args[1]
    db.claim_setting.return_value = False                      # в этом окне уже напоминали
    await main._recordar_foto(PH, {"phone": PH}, "hola??")
    alert.assert_awaited_once()
