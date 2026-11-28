"""Соцсеть вместо фото — сначала человек (решение 2026-11-27: «инст надо подтвердить сначала человеку, чтобы
продолжать»). До этого (с 2026-10-31) бот засчитывал фото сам и мог сразу предложить время звонка.

Теперь («не человек включается, а просто бот ждёт одобрения»): бот остаётся главным, но ждёт — отметка
extra_data.red_pendiente, на текст лида молчит, догоны не шлёт; Ане ник с кнопками «Подходит» (как одобренное фото, бот
продолжает) / «Попросить фото» (её фраза); те же кнопки в карточке CRM. Модель и календарь — заглушки."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import agente
import ai_conversation as rag
import db
import escalation
import main
import actions
import crm_extra_api
import manager_bot as mb
import mini_api
import sender
import servicio
from tests.test_agente_tools_2026_10_31 import CALIF, _cal, agencia, dialogo, fin
from tests.test_rag_e2e import all_text

ADMIN_ID = 999


# ── агент (agency_mode='agent', живой режим) ──

@pytest.mark.asyncio
async def test_nick_without_at_saved_by_model_goes_to_review(monkeypatch):
    """Ник без «@» код не узнаёт, модель сохраняет (guardar_dato instagram) — ответ модели не уходит, на проверку."""
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"insta": [
        ("tool", "guardar_dato", {"campo": "instagram", "valor": "juan.abogado36"}),
        ("tool", "horarios_libres", {}),
        fin(["¡Gracias! 😊", servicio.INVITACION])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("mi insta es juan.abogado36")
    assert all_text(res) == [] and res["revision_red_social"] == "@juan.abogado36"
    assert not res["extracted"].get("photo_received") and not _cal().created


@pytest.mark.asyncio
async def test_our_account_is_not_his_photo(monkeypatch):
    """«Te vi en @matchmatchagency» — наш аккаунт, не его: не на проверку, бот отвечает как обычно."""
    d, g = dialogo(monkeypatch, {**CALIF, "photo_received": False}, {"matchmatch": [
        fin(["Qué bien 😊 Me mandas fotos tuyas por aquí por favor"])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    res = await d.say("ya te sigo en @matchmatchagency")
    assert not res.get("revision_red_social") and all_text(res)


@pytest.mark.asyncio
async def test_approved_social_model_knows_no_photo(monkeypatch):
    """После «Подходит»: модель видит, что Instagram проверен и фото не было (без «gracias por las fotos»)."""
    d, g = dialogo(monkeypatch, CALIF, {"revisaste su Instagram": [fin([servicio.INVITACION])]})
    agencia(d)
    d._add("anna", servicio.FOTOS)
    d._add("lead", "@juan.abogado36")
    res = await d.say(agente.RED_APROBADA)
    ctx = g.contextos[0]
    assert "ya revisaste su Instagram" in ctx["mensaje_del_cliente"] and "фото" not in ctx["mensaje_del_cliente"]
    assert ctx.get("llego_foto") is False
    assert not res.get("revision_red_social")


def test_toca_revision_only_when_photo_is_the_step():
    datos = {"is_single": True, "age": 36, "profession": "abogado"}
    assert agente.toca_revision_red(datos, [])                                   # анкета собрана: фото — следующий шаг
    assert agente.toca_revision_red({"age": 36}, [servicio.FOTOS])               # только что просил фото
    assert agente.toca_revision_red({"age": 36}, [agente.FOTOS_CORTA])           # её короткая просьба без «?»
    assert not agente.toca_revision_red({"age": 36}, [servicio.ANKETA])          # ещё анкета, фото не просили
    assert not agente.toca_revision_red({**datos, "photo_received": True}, [])   # фото уже есть
    assert not agente.toca_revision_red({**datos, "videocall_event_id": "e1"}, [])   # звонок уже записан


def test_red_propia_skips_our_accounts():
    assert agente.red_propia("mi ig @juan.perez") == "@juan.perez"
    assert agente.red_propia("los vi en @matchmatchagency") is None
    assert agente.red_propia("mi correo juan@ejemplo.com") is None


# ── main: бот ждёт одобрения (не «отвечает человек»), Ане уведомление ──

@pytest.mark.asyncio
async def test_main_review_sets_waiting_not_manual(monkeypatch):
    upd = AsyncMock(); monkeypatch.setattr(db, "update_lead_fields", upd)
    pend = AsyncMock(); monkeypatch.setattr(db, "set_red_pendiente", pend)
    alert = AsyncMock(); monkeypatch.setattr(escalation, "notify_red_social", alert)
    send = AsyncMock(); monkeypatch.setattr(sender, "send", send)
    book = AsyncMock(); monkeypatch.setattr(main, "_handle_videocall_booking", book)
    lead = {"phone": "wa_5215512345678"}
    result = rag._result([], extracted={"age": 36}, revision_red_social="@juan.abogado36")
    await main._apply_ai_result("wa_5215512345678", lead, "@juan.abogado36", result)
    upd.assert_awaited_once_with("wa_5215512345678", age=36)          # данные сохранены, режим не трогаем
    pend.assert_awaited_once_with("wa_5215512345678", "@juan.abogado36")
    alert.assert_awaited_once_with(lead, "@juan.abogado36", espera=True)
    send.assert_not_awaited()
    book.assert_not_awaited()


@pytest.mark.asyncio
async def test_main_review_failures_alert_dev_and_do_not_crash(monkeypatch):
    monkeypatch.setattr(db, "set_red_pendiente", AsyncMock(side_effect=RuntimeError("db down")))
    monkeypatch.setattr(escalation, "notify_red_social", AsyncMock(side_effect=RuntimeError("tg down")))
    err = AsyncMock(); monkeypatch.setattr(escalation, "notify_error", err)
    await main._red_social_revision("wa_1", {"phone": "wa_1"}, "@x.y")
    assert [c.args[0] for c in err.await_args_list] == ["main.red_social.pendiente", "main.red_social.alert"]


@pytest.mark.asyncio
async def test_main_review_flag_failed_alert_does_not_promise_waiting(monkeypatch):
    monkeypatch.setattr(db, "set_red_pendiente", AsyncMock(side_effect=RuntimeError("db down")))
    monkeypatch.setattr(escalation, "notify_error", AsyncMock())
    send = AsyncMock(); monkeypatch.setattr(escalation, "_send_business_alert", send)
    await main._red_social_revision("wa_1", {"phone": "wa_1"}, "@x.y")
    text, kb = send.await_args.args[0], send.await_args.args[1]
    assert "Сбой" in text and "Бот ждет одобрения" not in text and "—" not in text
    assert not any("red_ok" in (b.get("callback_data") or "") for row in kb["inline_keyboard"] for b in row)


def _burst(monkeypatch, msgs, lead):
    monkeypatch.setattr(db, "get_unprocessed_inbound", AsyncMock(return_value=msgs))
    monkeypatch.setattr(db, "mark_messages_processed", AsyncMock())
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
    monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "bypass_phone_set", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"bot_paused": "0"}))
    photos = AsyncMock(); monkeypatch.setattr(main, "_process_photos", photos)
    run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
    return photos, run_ai


WAITING = {"whatsapp_name": "Juan", "phone": "wa_5215512345678", "interest": "agency",
           "extra_data": {"red_pendiente": {"red": "@juan.perez", "at": "2026-11-27T10:00:00+00:00"}}}


@pytest.mark.asyncio
async def test_waiting_lead_text_bot_stays_silent(monkeypatch):
    photos, run_ai = _burst(monkeypatch, [{"id": "t1", "text": "hola? sigues ahi", "meta": {"content_type": "text"}}], WAITING)
    await main._process_burst("wa_5215512345678")
    run_ai.assert_not_awaited()


@pytest.mark.asyncio
async def test_waiting_lead_photo_still_checked(monkeypatch):
    msgs = [{"id": "p1", "text": "[photo]", "meta": {"content_type": "photo", "content_uri": "https://x/p.jpg"}}]
    photos, run_ai = _burst(monkeypatch, msgs, WAITING)
    await main._process_burst("wa_5215512345678")
    photos.assert_awaited_once()


@pytest.mark.asyncio
async def test_waiting_ends_when_photo_approved(monkeypatch):
    lead = {**WAITING, "photo_received": True}
    photos, run_ai = _burst(monkeypatch, [{"id": "t1", "text": "y entonces?", "meta": {"content_type": "text"}}], lead)
    await main._process_burst("wa_5215512345678")
    run_ai.assert_awaited_once()


def test_red_pendiente_reads_lead_and_list_row():
    assert actions.red_pendiente(WAITING) == "@juan.perez"
    assert actions.red_pendiente({**WAITING, "photo_received": True}) is None
    assert actions.red_pendiente({"red_pendiente": '{"red": "@a.b"}'}) == "@a.b"          # строка списка, jsonb строкой
    assert actions.red_pendiente({"red_pendiente": {"red": "@a.b"}}) == "@a.b"
    assert actions.red_pendiente({}) is None


def test_followups_skip_waiting_but_event_link_goes():
    """Догоны ждущему не шлём; рассылки ивента со ссылкой на билет — шлём (владелица 2026-11-27: «ссылка пусть
    отправляется, тут нет ограничений, пусть покупают»)."""
    import inspect
    assert "red_pendiente" in inspect.getsource(db.due_followups)
    assert "red_pendiente" not in inspect.getsource(db.event_recipients)
    assert "red_pendiente" not in inspect.getsource(db.event_lead_candidates)


def test_release_and_resume_clear_waiting_and_one_guard_for_both_buttons():
    import inspect
    assert "- 'red_pendiente'" in inspect.getsource(db.set_auto)           # «Вернуть боту» — дальше решает бот
    assert "- 'red_pendiente'" in inspect.getsource(db.resume_lead)
    assert "photo_received IS NOT TRUE" in inspect.getsource(db.clear_red_pendiente)


# ── уведомление Ане ──

def test_red_url():
    assert escalation.red_url("@juan.perez") == "https://instagram.com/juan.perez"
    assert escalation.red_url("instagram.com/juan.perez") == "https://instagram.com/juan.perez"
    assert escalation.red_url("https://www.facebook.com/juan") == "https://www.facebook.com/juan"
    assert escalation.red_url("no es un perfil") is None


@pytest.mark.asyncio
async def test_alert_has_profile_link_and_decision_buttons(monkeypatch):
    send = AsyncMock(); monkeypatch.setattr(escalation, "_send_business_alert", send)
    await escalation.notify_red_social({"phone": "wa_1", "name": "Juan", "age": 36, "profession": "abogado"}, "@juan.perez")
    text, kb = send.await_args.args[0], send.await_args.args[1]
    assert "@juan.perez" in text and "Juan · 36 · abogado" in text and "Бот ждет одобрения" in text
    assert "—" not in text and "ё" not in text
    rows = kb["inline_keyboard"]
    assert rows[0][0]["url"] == "https://instagram.com/juan.perez"
    datos = [b.get("callback_data") for row in rows for b in row]
    assert f"{escalation.CB}:red_ok:wa_1" in datos and f"{escalation.CB}:red_foto:wa_1" in datos
    assert all(len(x.encode()) <= 64 for x in datos if x)                 # лимит Telegram на callback_data


# ── «Подходит» / «Попросить фото» (actions: общие для Telegram и CRM) ──

def _lead_db(monkeypatch, lead, whitelisted=False):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=whitelisted))


@pytest.mark.asyncio
async def test_aprobar_red_continues_like_approved_photo(monkeypatch):
    _lead_db(monkeypatch, {**WAITING, "funnel_stage": "photo_pending"})
    claim = AsyncMock(return_value=True); monkeypatch.setattr(db, "claim_photo_received", claim)
    clear = AsyncMock(return_value=True); monkeypatch.setattr(db, "clear_red_pendiente", clear)
    set_auto = AsyncMock(); monkeypatch.setattr(db, "set_auto", set_auto)
    stage = AsyncMock(return_value=True); monkeypatch.setattr(db, "set_funnel_stage", stage)
    run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
    assert await actions.aprobar_red("wa_5215512345678") == "ok"
    claim.assert_awaited_once()
    clear.assert_awaited_once()
    set_auto.assert_not_awaited()                                         # режим не трогаем: бот и так главный
    assert stage.await_args.args[1] == "qualified"
    assert run_ai.await_args.args[2] == agente.RED_APROBADA


@pytest.mark.asyncio
async def test_aprobar_red_does_not_move_stage_back(monkeypatch):
    _lead_db(monkeypatch, {**WAITING, "funnel_stage": "pitched"})
    monkeypatch.setattr(db, "claim_photo_received", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "clear_red_pendiente", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "set_auto", AsyncMock())
    stage = AsyncMock(); monkeypatch.setattr(db, "set_funnel_stage", stage)
    monkeypatch.setattr(main, "_run_ai", AsyncMock())
    assert await actions.aprobar_red("wa_5215512345678") == "ok"
    stage.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("lead,wl,esperado", [
    ({**WAITING, "photo_received": True}, False, "ya"),          # уже одобрено / фото пришло
    ({k: v for k, v in WAITING.items() if k != "extra_data"}, False, "ya"),   # старая кнопка: уже решили
    ({**WAITING, "do_not_contact": True}, False, "stop"),
    (WAITING, True, "stop"),                                     # стал клиентом агентства — бот ему не пишет
    (None, False, "no_lead"),
])
async def test_aprobar_red_guards(monkeypatch, lead, wl, esperado):
    _lead_db(monkeypatch, lead, wl)
    claim = AsyncMock(return_value=True); monkeypatch.setattr(db, "claim_photo_received", claim)
    run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
    assert await actions.aprobar_red("wa_5215512345678") == esperado
    run_ai.assert_not_awaited()


@pytest.mark.asyncio
async def test_aprobar_red_double_press(monkeypatch):
    """Второе нажатие или «Попросить фото» уже сработало — тот же атомарный шаг вернул False."""
    _lead_db(monkeypatch, WAITING)
    monkeypatch.setattr(db, "clear_red_pendiente", AsyncMock(return_value=False))
    claim = AsyncMock(); monkeypatch.setattr(db, "claim_photo_received", claim)
    run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
    assert await actions.aprobar_red("wa_5215512345678") == "ya"
    claim.assert_not_awaited()
    run_ai.assert_not_awaited()


@pytest.mark.asyncio
async def test_aprobar_red_when_person_leads_chat_bot_stays_out(monkeypatch):
    _lead_db(monkeypatch, {**WAITING, "mode": "manual"})
    monkeypatch.setattr(db, "clear_red_pendiente", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "set_funnel_stage", AsyncMock(return_value=True))
    claim = AsyncMock(return_value=True); monkeypatch.setattr(db, "claim_photo_received", claim)
    set_auto = AsyncMock(); monkeypatch.setattr(db, "set_auto", set_auto)
    run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
    assert await actions.aprobar_red("wa_5215512345678") == "manual"
    claim.assert_awaited_once()                                           # одобрено
    run_ai.assert_not_awaited()                                           # но бот не вклинивается
    set_auto.assert_not_awaited()


@pytest.mark.asyncio
async def test_pedir_foto_when_person_leads_chat_sends_nothing(monkeypatch):
    _lead_db(monkeypatch, {**WAITING, "mode": "manual"})
    monkeypatch.setattr(db, "clear_red_pendiente", AsyncMock(return_value=True))
    send = AsyncMock(); monkeypatch.setattr(sender, "send", send)
    assert await actions.pedir_foto_tras_red("wa_5215512345678") == "manual"
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_aprobar_red_failure_after_claim_alerts(monkeypatch):
    _lead_db(monkeypatch, WAITING)
    monkeypatch.setattr(db, "claim_photo_received", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "clear_red_pendiente", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "set_auto", AsyncMock())
    monkeypatch.setattr(main, "_run_ai", AsyncMock(side_effect=RuntimeError("openai down")))
    err = AsyncMock(); monkeypatch.setattr(escalation, "notify_error", err)
    assert await actions.aprobar_red("wa_5215512345678") == "error"
    assert err.await_args.args[0] == "actions.aprobar_red"


@pytest.mark.asyncio
async def test_pedir_foto_sends_her_phrase(monkeypatch):
    _lead_db(monkeypatch, WAITING)
    monkeypatch.setattr(db, "clear_red_pendiente", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "set_auto", AsyncMock())
    send = AsyncMock(return_value=1); monkeypatch.setattr(sender, "send", send)
    assert await actions.pedir_foto_tras_red("wa_5215512345678") == "ok"
    send.assert_awaited_once_with("wa_5215512345678", [agente.FOTOS_CORTA])


@pytest.mark.asyncio
async def test_pedir_foto_double_press_sends_once(monkeypatch):
    _lead_db(monkeypatch, WAITING)
    monkeypatch.setattr(db, "clear_red_pendiente", AsyncMock(return_value=False))   # другой клик уже снял отметку
    send = AsyncMock(); monkeypatch.setattr(sender, "send", send)
    assert await actions.pedir_foto_tras_red("wa_5215512345678") == "ya"
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_pedir_foto_not_sent_alerts(monkeypatch):
    _lead_db(monkeypatch, WAITING)
    monkeypatch.setattr(db, "clear_red_pendiente", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "set_auto", AsyncMock())
    monkeypatch.setattr(sender, "send", AsyncMock(return_value=0))
    err = AsyncMock(); monkeypatch.setattr(escalation, "notify_error", err)
    assert await actions.pedir_foto_tras_red("wa_5215512345678") == "error"
    err.assert_awaited_once()


# ── кнопки в Telegram (manager_bot) ──

@pytest.fixture
def io(monkeypatch):
    monkeypatch.setattr(mb.settings, "tg_manager_admin_ids", str(ADMIN_ID))
    reply, answer = AsyncMock(), AsyncMock()
    monkeypatch.setattr(mb, "_reply", reply)
    monkeypatch.setattr(mb, "_answer_callback", answer)
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    return {"reply": reply, "answer": answer}


def _cb(data: str) -> dict:
    return {"callback_query": {"id": "cbid", "data": data, "from": {"id": ADMIN_ID},
                               "message": {"message_id": 555, "chat": {"id": ADMIN_ID}}}}


@pytest.mark.asyncio
@pytest.mark.parametrize("res,texto", [("ok", "Бот продолжает"), ("ya", "уже решили"), ("stop", "не пишет"),
                                       ("error", "Напиши ему сама"), ("no_lead", "Не нашла"),
                                       ("manual", "Вернуть боту")])
async def test_tg_red_ok_replies(io, monkeypatch, res, texto):
    monkeypatch.setattr(actions, "aprobar_red", AsyncMock(return_value=res))
    await mb.handle_update(_cb(f"{escalation.CB}:red_ok:wa_1"))
    assert texto in io["reply"].await_args.args[1]
    assert "—" not in io["reply"].await_args.args[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("res,texto", [("ok", "попросил"), ("ya", "уже решили"), ("error", "Напиши ему сама"),
                                       ("manual", "Попроси фото сама")])
async def test_tg_red_foto_replies(io, monkeypatch, res, texto):
    monkeypatch.setattr(actions, "pedir_foto_tras_red", AsyncMock(return_value=res))
    await mb.handle_update(_cb(f"{escalation.CB}:red_foto:wa_1"))
    assert texto in io["reply"].await_args.args[1]


# ── CRM ──

def test_crm_lead_status_has_waiting_flag():
    assert mini_api._lead_status({**WAITING, "red_pendiente": WAITING["extra_data"]["red_pendiente"]})["redPendiente"] \
        == "@juan.perez"
    assert mini_api._lead_status({"phone": "wa_1"})["redPendiente"] is None


@pytest.mark.asyncio
async def test_crm_endpoint_calls_actions_and_logs(monkeypatch):
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_5215512345678"}))
    ok = AsyncMock(return_value="ok"); monkeypatch.setattr(actions, "aprobar_red", ok)
    log = AsyncMock(); monkeypatch.setattr(db, "log_manager_action", log)
    out = await crm_extra_api.red_social_decision("5215512345678", "ok", user={"name": "Аня"})
    assert out == {"status": "ok"}
    ok.assert_awaited_once_with("wa_5215512345678")
    assert log.await_args.args[1] == "red_social_ok"


@pytest.mark.asyncio
async def test_crm_endpoint_unknown_action_404():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        await crm_extra_api.red_social_decision("5215512345678", "borrar", user={})
    assert e.value.status_code == 404


# ── напоминание Ане, если не нажала за 3 часа (только днём по Мехико) ──

import scheduler  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

DIA = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)       # 12:00 в Мехико
NOCHE = datetime(2026, 11, 28, 8, 0, tzinfo=timezone.utc)      # 02:00 в Мехико


@pytest.mark.asyncio
async def test_reminder_once_with_buttons_in_daytime(monkeypatch):
    lead = {"phone": "wa_1", "name": "Juan", "extra_data": {"red_pendiente": {"red": "@juan.perez",
                                                                              "at": "2026-11-27T13:00:00+00:00"}}}
    monkeypatch.setattr(db, "red_pendientes_para_recordar", AsyncMock(return_value=[lead]))
    mark = AsyncMock(); monkeypatch.setattr(db, "mark_red_recordado", mark)
    send = AsyncMock(); monkeypatch.setattr(escalation, "_send_business_alert", send)
    assert await scheduler.run_red_social_reminders(DIA) == 1
    text, kb = send.await_args.args[0], send.await_args.args[1]
    assert text.startswith("⏰ Уже 5 ч ждет одобрения") and "@juan.perez" in text and "—" not in text
    assert any("red_ok" in (b.get("callback_data") or "") for row in kb["inline_keyboard"] for b in row)
    mark.assert_awaited_once_with("wa_1")


@pytest.mark.asyncio
async def test_reminder_not_at_night(monkeypatch):
    q = AsyncMock(return_value=[]); monkeypatch.setattr(db, "red_pendientes_para_recordar", q)
    assert await scheduler.run_red_social_reminders(NOCHE) == 0
    q.assert_not_awaited()


def test_reminder_query_once_not_clients():
    import inspect
    src = inspect.getsource(db.red_pendientes_para_recordar)
    assert "recordado" in src and "bot_whitelist" in src and "photo_received IS NOT TRUE" in src


@pytest.mark.asyncio
async def test_tick_reminds_even_when_paused(monkeypatch):
    rem = AsyncMock(return_value=0); monkeypatch.setattr(scheduler, "run_red_social_reminders", rem)
    monkeypatch.setattr(scheduler, "_bot_paused", AsyncMock(return_value=True))
    monkeypatch.setattr(scheduler, "run_pause_digest", AsyncMock())
    import tech_report
    monkeypatch.setattr(tech_report, "run", AsyncMock())
    await scheduler.tick()
    rem.assert_awaited_once()


@pytest.mark.asyncio
async def test_event_lead_instagram_also_waits(monkeypatch):
    """Лид ивента: Instagram вместо фото — тоже ждём одобрения человека, как в агентстве (владелица 2026-11-28)."""
    lead = {"interest": "event", "name": "Iván", "is_single": True, "age": 38, "profession": "arquitecto",
            "photo_received": False}
    d, g = dialogo(monkeypatch, lead, {"instagram": [fin(["¡Gracias! 😊"])]})
    d._add("lead", "novia rusa")
    d._add("anna", servicio.FOTOS)
    res = await d.say("no tengo fotos, te paso mi instagram @ivan.arq38")
    assert all_text(res) == [] and res["revision_red_social"] == "@ivan.arq38"
    assert not res["extracted"].get("photo_received")
