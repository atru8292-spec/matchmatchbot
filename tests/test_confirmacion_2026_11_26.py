"""Подтверждение звонка утром (шаг 3, владелица 2026-11-26): кнопки, ответы, отмена, «не подтвердил», получатели."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import confirmacion as cf
import db
import escalation
import gcal
import sender
from config import settings

NOW = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)      # 08:00 CDMX
CALL = NOW + timedelta(hours=3)


def _lead(phone="tg_555", estado="pendiente", at=CALL, **extra):
    return {"phone": phone, "name": "Juan", "videocall_at": CALL, "videocall_event_id": "ev1",
            "extra_data": {"call_confirm": {"estado": estado, "at": at.isoformat(),
                                            "enviado": NOW.isoformat()},
                           "videocall_assignee": "Рита", "videocall_calendar": "cal1", **extra}}


@pytest.fixture
def io(monkeypatch):
    m = {"set": AsyncMock(), "clear": AsyncMock(), "stage": AsyncMock(), "send": AsyncMock(return_value=1),
         "alert": AsyncMock(return_value=1), "cancel": AsyncMock(), "active": AsyncMock(return_value=False),
         "err": AsyncMock()}
    monkeypatch.setattr(gcal, "event_active", m["active"])
    monkeypatch.setattr(escalation, "notify_error", m["err"])
    monkeypatch.setattr(db, "set_call_confirm", m["set"])
    monkeypatch.setattr(db, "clear_videocall_booking", m["clear"])
    monkeypatch.setattr(db, "set_funnel_stage", m["stage"])
    monkeypatch.setattr(sender, "send", m["send"])
    monkeypatch.setattr(escalation, "notify_call_confirm", m["alert"])
    monkeypatch.setattr(gcal, "cancel_event", m["cancel"])
    return m


@pytest.mark.parametrize("texto,esperado", [
    ("✅ Confirmo", "confirmo"), ("🕐 Cambiar horario", "cambiar"), ("❌ Cancelar", "cancelar"),
    ("Sí", "confirmo"), ("si ahí estaré 👍", "confirmo"), ("ok", "confirmo"), ("cancelar la llamada", "cancelar"),
    ("si pero mejor a las 5", None), ("no voy a poder", None), ("hola", None), ("", None),
])
def test_accion(texto, esperado):
    assert cf.accion(texto) == esperado


def test_teclado_solo_telegram():
    assert cf.teclado_para("tg_1") is cf.TECLADO
    assert cf.teclado_para("wa_5215512345678") is None
    labels = [b["text"] for row in cf.TECLADO["keyboard"] for b in row]
    assert labels == list(cf.LABELS)


def test_esperando_solo_esta_reserva():
    assert cf.esperando(_lead(), NOW)
    assert not cf.esperando(_lead(at=CALL - timedelta(hours=1)), NOW)        # перенесли — старое ожидание не считается
    assert not cf.esperando(_lead(estado="confirmado"), NOW)
    assert not cf.esperando(_lead(), CALL + timedelta(minutes=1))           # звонок уже начался
    assert not cf.esperando({"phone": "tg_1", "videocall_at": CALL, "extra_data": {}}, NOW)


@pytest.mark.asyncio
async def test_confirmo(io):
    assert await cf.manejar("tg_555", _lead(), "✅ Confirmo", manual=False, now=NOW)
    assert io["set"].call_args.args[1]["estado"] == "confirmado"
    io["send"].assert_awaited_once_with("tg_555", [cf.RESP_CONFIRMO])
    assert io["alert"].call_args.args[1] == "confirmo"
    io["cancel"].assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelar_quita_calendario_y_reserva(io):
    assert await cf.manejar("tg_555", _lead(), "❌ Cancelar", manual=False, now=NOW)
    io["cancel"].assert_awaited_once_with("ev1", "cal1")
    io["clear"].assert_awaited_once_with("tg_555")
    assert io["stage"].call_args.args[:2] == ("tg_555", "qualified")
    io["send"].assert_awaited_once_with("tg_555", [cf.RESP_CANCELAR])
    assert io["alert"].call_args.kwargs.get("calendario_ok") is True


@pytest.mark.asyncio
async def test_cancelar_calendario_falla_avisa(io):
    io["cancel"].side_effect = RuntimeError("google")
    assert await cf.manejar("tg_555", _lead(), "cancelar", manual=False, now=NOW)
    io["clear"].assert_awaited_once()
    assert io["alert"].call_args.kwargs.get("calendario_ok") is False


@pytest.mark.asyncio
async def test_cambiar_va_al_ai(io):
    assert not await cf.manejar("tg_555", _lead(), "🕐 Cambiar horario", manual=False, now=NOW)
    assert io["set"].call_args.args[1]["estado"] == "cambio"
    assert io["alert"].call_args.args[1] == "cambiar"
    io["send"].assert_not_awaited()


@pytest.mark.asyncio
async def test_manual_cancelar_bot_responde(io):
    """Владелица 2026-11-28: после записи чат всегда у человека — кнопки отвечает бот и в ручном режиме."""
    assert await cf.manejar("tg_555", _lead(), "❌ Cancelar", manual=True, now=NOW)
    io["cancel"].assert_awaited()
    io["clear"].assert_awaited()
    assert io["send"].call_args.args[1] == [cf.RESP_CANCELAR]
    assert io["alert"].call_args.args[1] == "cancelar" and not io["alert"].call_args.kwargs.get("manual")


@pytest.mark.asyncio
async def test_manual_confirmo_bot_responde(io):
    assert await cf.manejar("tg_555", _lead(), "✅ Confirmo", manual=True, now=NOW)
    assert io["send"].call_args.args[1] == [cf.RESP_CONFIRMO]
    assert io["alert"].call_args.args[1] == "confirmo" and not io["alert"].call_args.kwargs.get("manual")
    assert io["set"].call_args.args[1]["estado"] == "confirmado"


@pytest.mark.asyncio
async def test_manual_cambiar_pregunta_hora_y_avisa(io):
    """Перенос в ручном режиме AI не ведёт: бот спрашивает удобное время, человеку алерт «перенеси сама»."""
    assert await cf.manejar("tg_555", _lead(), "🕐 Cambiar horario", manual=True, now=NOW)
    assert io["send"].call_args.args[1] == [cf.RESP_CAMBIAR_MANUAL]
    assert io["alert"].call_args.args[1] == "cambiar" and io["alert"].call_args.kwargs.get("manual") is True
    assert io["set"].call_args.args[1]["estado"] == "cambio"
    io["cancel"].assert_not_awaited()


@pytest.mark.asyncio
async def test_sin_espera_o_whatsapp_camino_normal(io):
    assert not await cf.manejar("tg_555", _lead(estado="confirmado"), "si", manual=False, now=NOW)
    assert not await cf.manejar("wa_5215512345678", _lead(phone="wa_5215512345678"), "si", manual=False, now=NOW)
    assert not await cf.manejar("tg_555", _lead(), "si pero a las 5", manual=False, now=NOW)
    io["send"].assert_not_awaited()


@pytest.mark.asyncio
async def test_sin_respuesta_una_vez_y_no_antes_de_30_min(io, monkeypatch):
    due = AsyncMock(return_value=[_lead()])
    monkeypatch.setattr(db, "due_call_confirm_alerts", due)
    # напоминание только что ушло (звонок рано утром) — ещё ждём
    assert await cf.alertar_sin_respuesta(NOW + timedelta(minutes=10)) == 0
    assert await cf.alertar_sin_respuesta(CALL - timedelta(minutes=50)) == 1
    assert io["set"].call_args.args[1]["alertado"] is True
    assert io["alert"].call_args.args[1] == "sin_respuesta"
    due.return_value = [_lead(alertado=True)]
    lead = _lead(); lead["extra_data"]["call_confirm"]["alertado"] = True
    due.return_value = [lead]
    assert await cf.alertar_sin_respuesta(CALL - timedelta(minutes=40)) == 0


@pytest.mark.asyncio
async def test_recipients_like_other_alerts(monkeypatch):
    """2026-12-02: подтверждение звонка — как остальные алерты (тестовые Аня и Рита видят сами, разработке — нет)."""
    monkeypatch.setattr(settings, "tg_alerts_chat_id", "111")
    monkeypatch.setattr(settings, "tg_manager_chat_id", "111,222,333")
    assert await escalation._confirm_recipients("tg_111") == ("111",)               # лид разработки — ей
    # 2026-12-07: всей команде, разработке тоже
    assert await escalation._confirm_recipients("tg_222") == ("111", "222", "333")  # тестовый лид Ани — команде
    assert await escalation._confirm_recipients("tg_999") == ("111", "222", "333")


@pytest.mark.asyncio
async def test_alerta_texto(monkeypatch):
    sent = []

    async def fake(token, chat, text, markup=None):
        sent.append((chat, text)); return True
    monkeypatch.setattr(escalation, "_send_telegram", fake)
    monkeypatch.setattr(escalation, "_confirm_recipients", AsyncMock(return_value=("111",)))
    await escalation.notify_call_confirm(_lead(), "cancelar", CALL, calendario_ok=False)
    chat, text = sent[0]
    assert chat == "111" and "Отменил" in text and "Рита" in text and "НЕ убралось" in text and "11:00" in text


@pytest.mark.asyncio
async def test_recordatorio_con_botones(monkeypatch):
    import scheduler
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={}))
    monkeypatch.setattr(db, "due_call_reminders", AsyncMock(return_value=[
        {"phone": "tg_555", "videocall_at": CALL, "videocall_event_id": "ev1", "videocall_calendar": None},
        {"phone": "wa_5215512345678", "videocall_at": CALL, "videocall_event_id": "ev2", "videocall_calendar": None}]))
    monkeypatch.setattr(gcal, "event_active", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "mark_videocall_reminded", AsyncMock())
    rec = AsyncMock()
    monkeypatch.setattr(db, "set_call_confirm", rec)
    send = AsyncMock(return_value=1)
    monkeypatch.setattr(sender, "send", send)
    assert await scheduler.run_call_reminders(NOW) == 2
    kb = {c.args[0]: c.kwargs.get("keyboard") for c in send.call_args_list}
    assert kb == {"tg_555": cf.TECLADO, "wa_5215512345678": None}
    assert [c.args[0] for c in rec.call_args_list] == ["tg_555"]     # ждём ответа только в Telegram


@pytest.mark.asyncio
async def test_cancelar_google_tragó_error_no_dice_quitado(io):
    io["active"].return_value = True          # cancel_event не бросил, но событие живо
    assert await cf.manejar("tg_555", _lead(), "❌ Cancelar", manual=False, now=NOW)
    assert io["alert"].call_args.kwargs.get("calendario_ok") is False


@pytest.mark.asyncio
async def test_fallo_tras_efecto_no_va_al_ai(io):
    io["send"].side_effect = RuntimeError("tg down")
    assert await cf.manejar("tg_555", _lead(), "✅ Confirmo", manual=False, now=NOW)      # не в AI — без двойного ответа
    assert io["alert"].call_args.args[1] == "confirmo"
    io["clear"].side_effect = RuntimeError("db")
    assert await cf.manejar("tg_555", _lead(), "❌ Cancelar", manual=False, now=NOW)
    assert io["err"].await_count >= 2


@pytest.mark.asyncio
async def test_respuesta_libre_marca_respondio_y_no_alerta(io, monkeypatch):
    assert not await cf.manejar("tg_555", _lead(), "si pero llego 10 min tarde", manual=False, now=NOW)
    assert io["set"].call_args.args[1]["respondio"] is True
    lead = _lead(); lead["extra_data"]["call_confirm"]["respondio"] = True
    monkeypatch.setattr(db, "due_call_confirm_alerts", AsyncMock(return_value=[lead]))
    assert await cf.alertar_sin_respuesta(CALL - timedelta(minutes=50)) == 0


@pytest.mark.asyncio
async def test_manual_tap_repetido_un_alerta(io):
    """Повторный тап после отмены: бронь уже снята (estado «cancelado») — обычный путь, второго алерта нет."""
    assert await cf.manejar("tg_777", _lead(phone="tg_777"), "❌ Cancelar", manual=True, now=NOW)
    assert not await cf.manejar("tg_777", _lead(phone="tg_777", estado="cancelado"), "❌ Cancelar",
                                manual=True, now=NOW)
    assert io["alert"].await_count == 1


@pytest.mark.asyncio
async def test_recordatorio_no_enviado_no_espera(monkeypatch):
    import scheduler
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={}))
    monkeypatch.setattr(db, "due_call_reminders", AsyncMock(return_value=[
        {"phone": "tg_555", "videocall_at": CALL, "videocall_event_id": "ev1", "videocall_calendar": None}]))
    monkeypatch.setattr(gcal, "event_active", AsyncMock(return_value=True))
    mark = AsyncMock()
    monkeypatch.setattr(db, "mark_videocall_reminded", mark)
    rec = AsyncMock()
    monkeypatch.setattr(db, "set_call_confirm", rec)
    monkeypatch.setattr(sender, "send", AsyncMock(return_value=0))
    assert await scheduler.run_call_reminders(NOW) == 0
    assert [c.args[1]["estado"] for c in rec.call_args_list] == ["pendiente", "no_enviado"]
    mark.assert_not_awaited()


def test_sql_2h_sin_telegram_y_reset_limpia():
    import inspect
    assert "NOT LIKE 'tg\\\\_%'" in inspect.getsource(db.due_videocall_reminders)
    assert "- 'videocall_meet'" in inspect.getsource(db.clear_videocall_booking)
    from scripts import reset_test_lead
    assert "- 'call_confirm'" in reset_test_lead.RESET_SQL



@pytest.mark.asyncio
async def test_manual_texto_propio_es_de_anya(io):
    """Ручной режим: «ok» своими словами — ответ Ане, не кнопка; бот не отвечает и ничего не меняет (ревью 2026-11-28)."""
    for txt in ("ok", "va", "si", "cancelar"):
        assert not await cf.manejar("tg_555", _lead(), txt, manual=True, now=NOW)
    io["send"].assert_not_awaited()
    io["cancel"].assert_not_awaited()
    io["alert"].assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelar_estado_antes_del_calendario(io):
    orden = []
    io["set"].side_effect = lambda *a, **k: orden.append("estado")
    io["cancel"].side_effect = lambda *a, **k: orden.append("calendario")
    assert await cf.manejar("tg_555", _lead(), "❌ Cancelar", manual=False, now=NOW)
    assert orden[:2] == ["estado", "calendario"]
