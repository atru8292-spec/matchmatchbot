"""Unit-тесты manager_bot.py (блок 11) — менеджер-бот в Telegram.

Изоляция:
- _reply / _answer_callback заменяем AsyncMock (реальный Telegram не дёргаем).
- db.* и main._run_ai/_send_scenario мокаем через monkeypatch.
- Админский user_id задаём через settings.tg_manager_admin_ids (property пересчитает).
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import db
import escalation
import main
import manager_bot as mb

ADMIN_ID = 999
STRANGER_ID = 111


@pytest.fixture(autouse=True)
def _patch_io(monkeypatch):
    """Разрешить ADMIN_ID и заглушить исходящие Telegram-вызовы."""
    monkeypatch.setattr(mb.settings, "tg_manager_admin_ids", str(ADMIN_ID))
    reply = AsyncMock()
    answer = AsyncMock()
    monkeypatch.setattr(mb, "_reply", reply)
    monkeypatch.setattr(mb, "_answer_callback", answer)
    return {"reply": reply, "answer": answer}


def _photo_pending(monkeypatch):
    """Фото «на проверке» (actions.decidir_foto, 2026-12-07): не клиент, одно пограничное фото."""
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "resolve_manual_photos", AsyncMock(return_value=1))
    monkeypatch.setattr(db, "clear_foto_pendiente", AsyncMock(return_value=True))


def _msg(text: str, uid: int = ADMIN_ID) -> dict:
    return {"message": {"text": text, "from": {"id": uid, "first_name": "Anna"},
                        "chat": {"id": uid}}}


def _cb(data: str, uid: int = ADMIN_ID) -> dict:
    return {"callback_query": {"id": "cbid", "data": data, "from": {"id": uid},
                               "message": {"message_id": 555, "chat": {"id": uid}}}}


# ===== Утилиты =====

class TestUtils:
    def test_is_admin_true(self):
        assert mb.is_admin(ADMIN_ID) is True

    def test_is_admin_false(self):
        assert mb.is_admin(STRANGER_ID) is False

    def test_is_admin_bad_type(self):
        assert mb.is_admin(None) is False

    def test_norm_phone_digits(self):
        assert mb._norm_phone("+52 123 456-7890") == "wa_521234567890"

    def test_norm_phone_already_wa(self):
        assert mb._norm_phone("wa_521234567890") == "wa_521234567890"

    def test_norm_phone_no_digits_returns_none(self):
        assert mb._norm_phone("abc") is None

    def test_digits_strips_prefix(self):
        assert mb._digits("wa_521234567890") == "521234567890"

    def test_actor_username(self):
        assert mb._actor({"username": "anna", "id": 5}) == "@anna"

    def test_actor_first_name(self):
        assert "tg:5" in mb._actor({"first_name": "Anna", "id": 5})


# ===== Авторизация =====

class TestAuth:
    async def test_non_admin_message_denied(self, _patch_io, monkeypatch):
        list_mock = AsyncMock()
        monkeypatch.setattr(db, "list_active_leads", list_mock)
        await mb.handle_update(_msg("/leads", uid=STRANGER_ID))
        list_mock.assert_not_awaited()
        call = _patch_io["reply"].call_args
        reply = call.args[1].lower()
        assert "закрытый" in reply and "доступ" in reply
        # контакт для запроса доступа присутствует в тексте
        assert "@arinashrr" in call.args[1]
        # и кнопкой на t.me
        kb = call.args[2]
        urls = [b.get("url") for row in kb["inline_keyboard"] for b in row]
        assert "https://t.me/arinashrr" in urls

    async def test_non_admin_callback_denied(self, _patch_io, monkeypatch):
        set_mock = AsyncMock()
        monkeypatch.setattr(db, "set_manual", set_mock)
        await mb.handle_update(_cb("mb:takeover:wa_1", uid=STRANGER_ID))
        set_mock.assert_not_awaited()
        _patch_io["answer"].assert_awaited()


# ===== Команды =====

class TestCommands:
    async def test_help(self, _patch_io):
        await mb.handle_update(_msg("/help"))
        first, second = _patch_io["reply"].call_args_list
        assert "/leads" in first.args[1]
        assert "/stop_bot" in first.args[1]
        # отдельным сообщением — постоянная клавиатура управления
        kb = second.args[2]["keyboard"]
        assert [b["text"] for row in kb for b in row] == [mb.BTN_STOP, mb.BTN_START, mb.BTN_STATUS]

    async def test_start_still_shows_help_with_crm(self, _patch_io):
        await mb.handle_update(_msg("/start"))
        first = _patch_io["reply"].call_args_list[0]
        assert "/leads" in first.args[1]
        assert "web_app" in first.args[2]["inline_keyboard"][0][0]  # кнопка CRM на месте

    async def test_non_command_text_shows_help(self, _patch_io):
        await mb.handle_update(_msg("привет"))
        assert "/leads" in _patch_io["reply"].call_args.args[1]

    async def test_unknown_command(self, _patch_io):
        await mb.handle_update(_msg("/foobar"))
        assert "Не знаю такой команды" in _patch_io["reply"].call_args.args[1]

    async def test_leads_calls_db(self, _patch_io, monkeypatch):
        list_mock = AsyncMock(return_value=[])
        monkeypatch.setattr(db, "list_active_leads", list_mock)
        await mb.handle_update(_msg("/leads"))
        list_mock.assert_awaited_once_with(15, None)

    async def test_leads_with_valid_stage(self, _patch_io, monkeypatch):
        list_mock = AsyncMock(return_value=[])
        monkeypatch.setattr(db, "list_active_leads", list_mock)
        await mb.handle_update(_msg("/leads qualifying"))
        list_mock.assert_awaited_once_with(15, "qualifying")

    async def test_leads_invalid_stage_shows_all(self, _patch_io, monkeypatch):
        """Непонятный фильтр не ошибка — просто показываем всех (stage=None)."""
        list_mock = AsyncMock(return_value=[])
        monkeypatch.setattr(db, "list_active_leads", list_mock)
        await mb.handle_update(_msg("/leads nonsense"))
        list_mock.assert_awaited_once_with(15, None)

    async def test_lead_no_args(self, _patch_io):
        await mb.handle_update(_msg("/lead"))
        assert "Формат" in _patch_io["reply"].call_args.args[1]

    async def test_lead_bad_phone(self, _patch_io):
        await mb.handle_update(_msg("/lead abc"))
        assert "Не похоже" in _patch_io["reply"].call_args.args[1]

    async def test_lead_not_found(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=None))
        await mb.handle_update(_msg("/lead wa_521234567890"))
        assert "не нашла" in _patch_io["reply"].call_args.args[1].lower()

    async def test_lead_found_sends_card_with_keyboard(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone",
                            AsyncMock(return_value={"phone": "wa_1", "funnel_stage": "new", "mode": "auto"}))
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
        monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=[]))
        await mb.handle_update(_msg("/lead wa_1"))
        # reply_markup (3-й позиционный) — клавиатура карточки
        call = _patch_io["reply"].call_args
        assert call.args[2]["inline_keyboard"]

    async def test_takeover_found(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "set_manual", AsyncMock(return_value=True))
        await mb.handle_update(_msg("/takeover wa_1"))
        reply = _patch_io["reply"].call_args.args[1]
        assert "бот молчит" in reply.lower()
        assert "сама" not in reply.lower()  # без личного обращения

    async def test_takeover_not_found(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "set_manual", AsyncMock(return_value=False))
        await mb.handle_update(_msg("/takeover wa_1"))
        assert "не нашла" in _patch_io["reply"].call_args.args[1].lower()

    async def test_release_found(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "resume_lead", AsyncMock(return_value=True))
        await mb.handle_update(_msg("/release wa_1"))
        assert "снова отвечает" in _patch_io["reply"].call_args.args[1].lower()

    async def test_stop_no_args(self, _patch_io):
        await mb.handle_update(_msg("/stop"))
        assert "Формат" in _patch_io["reply"].call_args.args[1]

    async def test_stop_found_uses_reason(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_1"}))
        block_mock = AsyncMock()
        monkeypatch.setattr(db, "block_lead", block_mock)
        await mb.handle_update(_msg("/stop wa_521234567890 спам и грубость"))
        block_mock.assert_awaited_once()
        assert block_mock.call_args.args[1] == "спам и грубость"
        # Терминология: Аня не видит слова «заблокир».
        reply = _patch_io["reply"].call_args.args[1]
        assert "больше не пишет" in reply.lower()
        assert "заблокир" not in reply.lower()

    async def test_stop_not_found(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=None))
        block_mock = AsyncMock()
        monkeypatch.setattr(db, "block_lead", block_mock)
        await mb.handle_update(_msg("/stop wa_1"))
        block_mock.assert_not_awaited()

    async def test_client_add_missing_reason(self, _patch_io, monkeypatch):
        add_mock = AsyncMock()
        monkeypatch.setattr(db, "add_to_whitelist", add_mock)
        await mb.handle_update(_msg("/client_add wa_1"))
        add_mock.assert_not_awaited()
        assert "Формат" in _patch_io["reply"].call_args.args[1]

    async def test_client_add_ok_passes_actor(self, _patch_io, monkeypatch):
        add_mock = AsyncMock()
        monkeypatch.setattr(db, "add_to_whitelist", add_mock)
        await mb.handle_update(_msg("/client_add wa_521234567890 VIP клиент"))
        add_mock.assert_awaited_once()
        assert add_mock.call_args.args[1] == "VIP клиент"
        # added_by — actor (по first_name Anna)
        assert "Anna" in add_mock.call_args.args[2]
        # Аня видит «клиент», не «whitelist».
        reply = _patch_io["reply"].call_args.args[1].lower()
        assert "клиент" in reply and "whitelist" not in reply

    async def test_client_add_bad_phone(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "add_to_whitelist", AsyncMock(side_effect=ValueError("bad")))
        await mb.handle_update(_msg("/client_add abc причина"))
        assert "Не похоже" in _patch_io["reply"].call_args.args[1]

    async def test_client_remove(self, _patch_io, monkeypatch):
        rm_mock = AsyncMock()
        monkeypatch.setattr(db, "remove_from_whitelist", rm_mock)
        await mb.handle_update(_msg("/client_remove wa_521234567890"))
        rm_mock.assert_awaited_once_with("wa_521234567890")

    async def test_clients_empty(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "list_whitelist", AsyncMock(return_value=[]))
        await mb.handle_update(_msg("/clients"))
        assert "клиент" in _patch_io["reply"].call_args.args[1].lower()

    async def test_clients_rows(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "list_whitelist", AsyncMock(return_value=[
            {"phone": "wa_521234567890", "reason": "VIP", "added_by": "@anna"}]))
        await mb.handle_update(_msg("/clients"))
        assert "521234567890" in _patch_io["reply"].call_args.args[1]

    async def test_command_exception_replies_gracefully(self, _patch_io, monkeypatch):
        """Падение хендлера → ловим, отвечаем по-человечески, не роняем вебхук."""
        monkeypatch.setattr(db, "list_active_leads", AsyncMock(side_effect=RuntimeError("db")))
        await mb.handle_update(_msg("/leads"))
        assert "не так" in _patch_io["reply"].call_args.args[1].lower()


# ===== Callback-кнопки =====

class TestCallbacks:
    async def test_bad_prefix(self, _patch_io):
        await mb.handle_update(_cb("xx:takeover:wa_1"))
        _patch_io["answer"].assert_awaited()

    async def test_unknown_action(self, _patch_io):
        await mb.handle_update(_cb("mb:frobnicate:wa_1"))
        assert "Неизвестное" in _patch_io["answer"].call_args.args[1]

    async def test_takeover(self, _patch_io, monkeypatch):
        set_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(db, "set_manual", set_mock)
        await mb.handle_update(_cb("mb:takeover:wa_521234567890"))
        set_mock.assert_awaited_once_with("wa_521234567890")
        _patch_io["answer"].assert_awaited()

    async def test_takeover_flips_button_to_release(self, _patch_io, monkeypatch):
        """После takeover кнопка на том же сообщении сразу → «Вернуть боту» (release)."""
        monkeypatch.setattr(db, "set_manual", AsyncMock(return_value=True))
        edit_mock = AsyncMock(); monkeypatch.setattr(mb, "_edit_reply_markup", edit_mock)
        await mb.handle_update(_cb("mb:takeover:wa_1"))
        edit_mock.assert_awaited_once()
        new_kb = edit_mock.call_args.args[2]
        actions = [b.get("callback_data", "") for row in new_kb["inline_keyboard"] for b in row]
        assert any("release" in a for a in actions)
        assert not any("takeover" in a for a in actions)

    async def test_takeover_not_found_no_edit(self, _patch_io, monkeypatch):
        """Лид не найден → кнопку не трогаем."""
        monkeypatch.setattr(db, "set_manual", AsyncMock(return_value=False))
        edit_mock = AsyncMock(); monkeypatch.setattr(mb, "_edit_reply_markup", edit_mock)
        await mb.handle_update(_cb("mb:takeover:wa_1"))
        edit_mock.assert_not_awaited()

    async def test_release(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "resume_lead", AsyncMock(return_value=True))
        await mb.handle_update(_cb("mb:release:wa_1"))
        _patch_io["reply"].assert_awaited()

    async def test_release_flips_button_to_takeover(self, _patch_io, monkeypatch):
        """После release кнопка на том же сообщении → «Общаться лично» (takeover)."""
        monkeypatch.setattr(db, "resume_lead", AsyncMock(return_value=True))
        edit_mock = AsyncMock(); monkeypatch.setattr(mb, "_edit_reply_markup", edit_mock)
        await mb.handle_update(_cb("mb:release:wa_1"))
        edit_mock.assert_awaited_once()
        new_kb = edit_mock.call_args.args[2]
        actions = [b.get("callback_data", "") for row in new_kb["inline_keyboard"] for b in row]
        assert any("takeover" in a for a in actions)

    async def test_block_found(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_1"}))
        block_mock = AsyncMock()
        monkeypatch.setattr(db, "block_lead", block_mock)
        await mb.handle_update(_cb("mb:block:wa_1"))
        block_mock.assert_awaited_once()
        # Терминология: нейтрально, без слова «заблокир» (тост + ответ).
        assert "заблокир" not in _patch_io["reply"].call_args.args[1].lower()
        assert "заблокир" not in _patch_io["answer"].call_args.args[1].lower()

    async def test_block_not_found(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=None))
        block_mock = AsyncMock()
        monkeypatch.setattr(db, "block_lead", block_mock)
        await mb.handle_update(_cb("mb:block:wa_1"))
        block_mock.assert_not_awaited()

    async def test_card(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone",
                            AsyncMock(return_value={"phone": "wa_1", "mode": "manual", "funnel_stage": "new"}))
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
        monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=[]))
        await mb.handle_update(_cb("mb:card:wa_1"))
        assert _patch_io["reply"].call_args.args[2]["inline_keyboard"]

    async def test_card_with_one_photo_sends_it_plain(self, _patch_io, monkeypatch):
        """1 фото → текст+кнопки отдельным сообщением, фото — обычным sendPhoto без подписи."""
        monkeypatch.setattr(db, "get_lead_by_phone",
                            AsyncMock(return_value={"phone": "wa_1", "mode": "auto", "funnel_stage": "new"}))
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
        monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=[
            {"storage_url": "https://x/1.jpg"}]))
        photo_mock = AsyncMock(); monkeypatch.setattr(mb, "_send_photo", photo_mock)
        await mb.handle_update(_cb("mb:card:wa_1"))
        # карточка (текст+кнопки) — отдельным сообщением
        assert _patch_io["reply"].call_args.args[2]["inline_keyboard"]
        photo_mock.assert_awaited_once_with(_patch_io["reply"].call_args.args[0], "https://x/1.jpg")

    async def test_card_with_multiple_photos_sends_album(self, _patch_io, monkeypatch):
        """2+ фото → ОДИН альбом (sendMediaGroup), не N отдельных "ещё фото"-сообщений."""
        monkeypatch.setattr(db, "get_lead_by_phone",
                            AsyncMock(return_value={"phone": "wa_1", "mode": "auto", "funnel_stage": "new"}))
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
        monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=[
            {"storage_url": "https://x/1.jpg"}, {"storage_url": "https://x/2.jpg"},
            {"storage_url": "https://x/3.jpg"}]))
        album_mock = AsyncMock(); monkeypatch.setattr(mb, "_send_media_group", album_mock)
        photo_mock = AsyncMock(); monkeypatch.setattr(mb, "_send_photo", photo_mock)
        await mb.handle_update(_cb("mb:card:wa_1"))
        # текст+кнопки — отдельным сообщением (карточка не пропала)
        assert _patch_io["reply"].call_args.args[2]["inline_keyboard"]
        # все 3 фото — одним вызовом альбома, поштучный _send_photo не звался
        album_mock.assert_awaited_once_with(_patch_io["reply"].call_args.args[0],
                                            ["https://x/1.jpg", "https://x/2.jpg", "https://x/3.jpg"])
        photo_mock.assert_not_awaited()

    async def test_photo_ok_full_path(self, _patch_io, monkeypatch):
        """photo_ok = путь ok: set_auto + mark_photo_received + qualified + _run_ai (фото было «на проверке»)."""
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_1"}))
        _photo_pending(monkeypatch)
        set_auto = AsyncMock(); monkeypatch.setattr(db, "set_auto", set_auto)
        mark = AsyncMock(); monkeypatch.setattr(db, "mark_photo_received", mark)
        stage = AsyncMock(return_value=True); monkeypatch.setattr(db, "set_funnel_stage", stage)
        run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
        await mb.handle_update(_cb("mb:photo_ok:wa_1"))
        set_auto.assert_awaited_once_with("wa_1")
        mark.assert_awaited_once_with("wa_1", True)
        assert stage.call_args.args[1] == "qualified"
        run_ai.assert_awaited_once()

    async def test_photo_ok_blocked_lead_aborts(self, _patch_io, monkeypatch):
        """do_not_contact=True → одобрение отменяется, бот НЕ пишет заблокированному."""
        monkeypatch.setattr(db, "get_lead_by_phone",
                            AsyncMock(return_value={"phone": "wa_1", "do_not_contact": True}))
        set_auto = AsyncMock(); monkeypatch.setattr(db, "set_auto", set_auto)
        run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
        await mb.handle_update(_cb("mb:photo_ok:wa_1"))
        set_auto.assert_not_awaited()
        run_ai.assert_not_awaited()
        assert "не пишет" in _patch_io["reply"].call_args.args[1].lower()

    async def test_photo_ok_not_found_aborts(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=None))
        set_auto = AsyncMock(); monkeypatch.setattr(db, "set_auto", set_auto)
        run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
        await mb.handle_update(_cb("mb:photo_ok:wa_1"))
        set_auto.assert_not_awaited()
        run_ai.assert_not_awaited()

    async def test_photo_ok_idempotent_no_double_pitch(self, _patch_io, monkeypatch):
        """Стадия уже 'qualified' (set_funnel_stage=False) → _run_ai НЕ вызывается повторно."""
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_1"}))
        monkeypatch.setattr(db, "set_auto", AsyncMock())
        monkeypatch.setattr(db, "mark_photo_received", AsyncMock())
        monkeypatch.setattr(db, "set_funnel_stage", AsyncMock(return_value=False))
        run_ai = AsyncMock(); monkeypatch.setattr(main, "_run_ai", run_ai)
        await mb.handle_update(_cb("mb:photo_ok:wa_1"))
        run_ai.assert_not_awaited()

    async def test_callback_missing_chat_id_answers_and_stops(self, _patch_io, monkeypatch):
        """message=None (удалённое сообщение) → answer + ранний выход, без действий."""
        set_mock = AsyncMock(); monkeypatch.setattr(db, "set_manual", set_mock)
        cq = {"callback_query": {"id": "cbid", "data": "mb:takeover:wa_1",
                                 "from": {"id": ADMIN_ID}, "message": None}}
        await mb.handle_update(cq)
        set_mock.assert_not_awaited()
        _patch_io["answer"].assert_awaited()

    async def test_photo_retry(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_1"}))
        _photo_pending(monkeypatch)
        monkeypatch.setattr(db, "set_auto", AsyncMock())
        send_scen = AsyncMock(); monkeypatch.setattr(main, "_send_scenario", send_scen)
        await mb.handle_update(_cb("mb:photo_retry:wa_1"))
        # 2026-12-07: «otra foto donde estés tú solito» (№11), как автоматический retry; №5 — общий «mándame tu foto»
        send_scen.assert_awaited_once_with("wa_1", 11)

    async def test_photo_retry_blocked_lead_aborts(self, _patch_io, monkeypatch):
        """do_not_contact=True → не пишем заблокированному даже по кнопке «Просить другое»."""
        monkeypatch.setattr(db, "get_lead_by_phone",
                            AsyncMock(return_value={"phone": "wa_1", "do_not_contact": True}))
        set_auto = AsyncMock(); monkeypatch.setattr(db, "set_auto", set_auto)
        send_scen = AsyncMock(); monkeypatch.setattr(main, "_send_scenario", send_scen)
        await mb.handle_update(_cb("mb:photo_retry:wa_1"))
        set_auto.assert_not_awaited()
        send_scen.assert_not_awaited()

    async def test_photo_reject_blocks_and_goodbye(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_1"}))
        _photo_pending(monkeypatch)
        monkeypatch.setattr(db, "get_scenario_title", AsyncMock(return_value="Прощание"))
        block_mock = AsyncMock(); monkeypatch.setattr(db, "block_lead", block_mock)
        send_scen = AsyncMock(); monkeypatch.setattr(main, "_send_scenario", send_scen)
        await mb.handle_update(_cb("mb:photo_reject:wa_1"))
        block_mock.assert_awaited_once()
        send_scen.assert_awaited_once_with("wa_1", 12)

    async def test_callback_exception_answers(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "set_manual", AsyncMock(side_effect=RuntimeError("db")))
        await mb.handle_update(_cb("mb:takeover:wa_1"))
        # ошибка поймана, answer вызван (спиннер погашен)
        _patch_io["answer"].assert_awaited()


# ===== Форматтеры =====

class TestFormatters:
    def test_leads_list_empty(self):
        assert "никого" in mb.format_leads_list([], None).lower()

    def test_leads_list_with_stage_header(self):
        out = mb.format_leads_list([], "qualifying")
        assert "Общаемся" in out

    def test_leads_list_rows(self):
        out = mb.format_leads_list(
            [{"whatsapp_name": "Juan", "phone": "wa_521234567890",
              "funnel_stage": "new", "mode": "manual"}], None)
        assert "Juan" in out and "521234567890" in out and "отвечает человек" in out

    def test_lead_card_fields_and_kb(self):
        lead = {"phone": "wa_1", "whatsapp_name": "Juan", "funnel_stage": "qualified",
                "mode": "auto", "age": 40, "is_single": True, "city": "CDMX"}
        text, kb = mb.format_lead_card(lead, [], whitelisted=True)
        assert "Juan" in text and "40" in text and "CDMX" in text
        # Клиент из списка → единая формулировка «Отвечает человек, бот молчит», без личного обращения.
        assert "отвечает человек, бот молчит" in text.lower()
        assert "whitelist" not in text.lower()
        assert "твой" not in text.lower() and "сама" not in text.lower()
        assert kb["inline_keyboard"]

    def test_lead_card_auto_shows_bot_answers(self):
        lead = {"phone": "wa_1", "whatsapp_name": "Juan", "funnel_stage": "new", "mode": "auto"}
        text, _ = mb.format_lead_card(lead, [], whitelisted=False)
        assert "Отвечает бот" in text

    def test_lead_card_manual_shows_manual_state(self):
        lead = {"phone": "wa_1", "mode": "manual", "funnel_stage": "new"}
        text, _ = mb.format_lead_card(lead, [], whitelisted=False)
        assert "Отвечает человек, бот молчит" in text
        assert "ты" not in text.lower()

    def test_lead_card_history_arrows(self):
        lead = {"phone": "wa_1", "mode": "auto", "funnel_stage": "new"}
        hist = [{"direction": "inbound", "sender": "lead", "text": "hola"},
                {"direction": "outbound", "sender": "anna", "text": "buenos dias"},
                {"direction": "outbound", "sender": "manager", "text": "te llamo"}]
        text, _ = mb.format_lead_card(lead, hist, whitelisted=False)
        assert "Клиент: hola" in text
        assert "Бот: buenos dias" in text
        assert "Оператор: te llamo" in text

    def test_lead_card_manual_shows_release_button(self):
        """mode=manual → кнопка 'Вернуть боту' (release), не 'Взять себе'."""
        lead = {"phone": "wa_1", "mode": "manual", "funnel_stage": "new"}
        _, kb = mb.format_lead_card(lead, [], whitelisted=False)
        actions = [b.get("callback_data", "") for row in kb["inline_keyboard"] for b in row]
        assert any("release" in a for a in actions)


# ===== config.manager_admin_ids =====

class TestAdminIdsConfig:
    def test_explicit_csv_parsed(self, monkeypatch):
        monkeypatch.setattr(mb.settings, "tg_manager_admin_ids", "100, 200 ,300")
        assert mb.settings.manager_admin_ids == frozenset({100, 200, 300})

    def test_empty_falls_back_to_chat_ids(self, monkeypatch):
        monkeypatch.setattr(mb.settings, "tg_manager_admin_ids", "")
        monkeypatch.setattr(mb.settings, "tg_manager_chat_id", "555")
        monkeypatch.setattr(mb.settings, "tg_alerts_chat_id", "666")
        assert mb.settings.manager_admin_ids == frozenset({555, 666})

    def test_non_numeric_ignored(self, monkeypatch):
        monkeypatch.setattr(mb.settings, "tg_manager_admin_ids", "100,abc,200")
        assert mb.settings.manager_admin_ids == frozenset({100, 200})


# ===== Команды ивента (блок 13) =====

class TestEventCommands:
    async def test_event_shows_settings(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={
            "event_active": "1", "event_date": "2026-08-15", "event_time": "20:30",
            "event_address": "Av X", "invitation_ready": "0"}))
        await mb.handle_update(_msg("/event"))
        reply = _patch_io["reply"].call_args.args[1]
        assert "2026-08-15" in reply and "Av X" in reply

    async def test_set_event_stores_and_activates(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_event 2026-08-15 20:30 | Av. Reforma 123, CDMX"))
        stored = {c.args[0]: c.args[1] for c in setm.call_args_list}
        assert stored["event_date"] == "2026-08-15"
        assert stored["event_time"] == "20:30"
        assert stored["event_address"] == "Av. Reforma 123, CDMX"
        assert stored["event_active"] == "1"

    async def test_set_event_bad_date(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_event 15-08-2026 20:30 | Av X"))
        setm.assert_not_awaited()
        assert "ГГГГ-ММ-ДД" in _patch_io["reply"].call_args.args[1]

    async def test_set_event_missing_pipe(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_event 2026-08-15 20:30 Av X"))
        setm.assert_not_awaited()
        assert "Формат" in _patch_io["reply"].call_args.args[1]

    async def test_event_off(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/event_off"))
        setm.assert_awaited_once_with("event_active", "0")

    async def test_set_invitation_stores_url_not_ready(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_invitation https://x/inv.jpg"))
        stored = {c.args[0]: c.args[1] for c in setm.call_args_list}
        assert stored["invitation_url"] == "https://x/inv.jpg"
        assert stored["invitation_ready"] == "0"

    async def test_set_invitation_rejects_non_url(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_invitation notaurl"))
        setm.assert_not_awaited()

    async def test_invitation_on_requires_url(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_setting", AsyncMock(return_value=None))
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/invitation_on"))
        setm.assert_not_awaited()

    async def test_invitation_on_sets_ready(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_setting", AsyncMock(return_value="https://x/inv.jpg"))
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/invitation_on"))
        setm.assert_awaited_once_with("invitation_ready", "1")


# ===== Callback подтверждения оплаты (блок 13) =====

class TestPaymentCallbacks:
    async def test_payment_ok_auto_by_service(self, _patch_io, monkeypatch):
        """selected_service='event' → сразу confirm_payment(event_attended)."""
        monkeypatch.setattr(db, "get_lead_by_phone",
                            AsyncMock(return_value={"phone": "wa_1", "selected_service": "event"}))
        conf = AsyncMock(); monkeypatch.setattr(mb.actions, "confirm_payment", conf)
        await mb.handle_update(_cb("mb:payment_ok:wa_1"))
        conf.assert_awaited_once()
        assert conf.call_args.args[1] == "event_attended"

    async def test_payment_ok_ambiguous_asks(self, _patch_io, monkeypatch):
        """selected_service пуст → уточняющие кнопки, confirm_payment НЕ зовём."""
        monkeypatch.setattr(db, "get_lead_by_phone",
                            AsyncMock(return_value={"phone": "wa_1", "selected_service": None}))
        conf = AsyncMock(); monkeypatch.setattr(mb.actions, "confirm_payment", conf)
        await mb.handle_update(_cb("mb:payment_ok:wa_1"))
        conf.assert_not_awaited()
        kb = _patch_io["reply"].call_args.args[2]
        data = [b.get("callback_data", "") for row in kb["inline_keyboard"] for b in row]
        assert any("payment_event" in a for a in data)

    async def test_payment_ok_not_found(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=None))
        conf = AsyncMock(); monkeypatch.setattr(mb.actions, "confirm_payment", conf)
        await mb.handle_update(_cb("mb:payment_ok:wa_1"))
        conf.assert_not_awaited()

    async def test_payment_event(self, _patch_io, monkeypatch):
        conf = AsyncMock(); monkeypatch.setattr(mb.actions, "confirm_payment", conf)
        await mb.handle_update(_cb("mb:payment_event:wa_1"))
        assert conf.call_args.args[1] == "event_attended"

    async def test_payment_client(self, _patch_io, monkeypatch):
        conf = AsyncMock(); monkeypatch.setattr(mb.actions, "confirm_payment", conf)
        await mb.handle_update(_cb("mb:payment_client:wa_1"))
        assert conf.call_args.args[1] == "client_agency"


class TestSetEventValidation:
    async def test_set_event_missing_time(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_event 2026-08-15 | Av X"))
        setm.assert_not_awaited()
        assert "времени" in _patch_io["reply"].call_args.args[1].lower()


class TestLinkCommands:
    async def test_set_event_link_stores(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_event_link https://pay.example/evt"))
        setm.assert_awaited_once_with("event_link", "https://pay.example/evt")

    async def test_set_event_link_rejects_non_url(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_event_link notaurl"))
        setm.assert_not_awaited()

    async def test_set_course_link_stores(self, _patch_io, monkeypatch):
        setm = AsyncMock(); monkeypatch.setattr(db, "set_setting", setm)
        await mb.handle_update(_msg("/set_course_link https://rusaencdmx.com/curso"))
        setm.assert_awaited_once_with("course_link", "https://rusaencdmx.com/curso")

    async def test_event_shows_links(self, _patch_io, monkeypatch):
        monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={
            "event_active": "1", "event_date": "2026-08-15", "event_link": "https://pay/x",
            "course_link": "https://c/curso", "invitation_ready": "1"}))
        await mb.handle_update(_msg("/event"))
        reply = _patch_io["reply"].call_args.args[1]
        assert "https://pay/x" in reply and "https://c/curso" in reply


# ===== Управление ботом: пауза / включение / статус =====

ADMIN2_ID = 998


@pytest.fixture
def ctl(monkeypatch, _patch_io):
    """Два админа, настройки в памяти, запись и уведомления — моки."""
    monkeypatch.setattr(mb.settings, "tg_manager_admin_ids", f"{ADMIN_ID},{ADMIN2_ID}")
    store = {"bot_paused": "0", "scheduler_enabled": "0", "event_active": "0"}

    async def get_settings(keys):
        return {k: store[k] for k in keys if k in store}

    async def set_setting(k, v):
        store[k] = v

    set_mock = AsyncMock(side_effect=set_setting)
    monkeypatch.setattr(db, "get_settings", AsyncMock(side_effect=get_settings))
    monkeypatch.setattr(db, "set_setting", set_mock)
    monkeypatch.setattr(db, "count_manual_leads", AsyncMock(return_value=3))
    send_tg = AsyncMock()
    monkeypatch.setattr(escalation, "_send_telegram", send_tg)
    edit = AsyncMock(); monkeypatch.setattr(mb, "_edit_reply_markup", edit)
    return {"store": store, "set": set_mock, "tg": send_tg, "edit": edit, **_patch_io}


def _fresh_yes() -> str:
    import time
    return f"bot:resume_yes:{int(time.time())}"


def _texts(mock) -> list[str]:
    return [c.args[1] for c in mock.call_args_list]


class TestBotControl:
    @pytest.mark.parametrize("text", [mb.BTN_STOP, "/stop_bot"])
    async def test_stop_sets_pause_and_notifies_other_admins(self, ctl, text):
        await mb.handle_update(_msg(text))
        assert ctl["store"]["bot_paused"] == "1"
        ctl["set"].assert_awaited_once_with("bot_paused", "1")
        assert _texts(ctl["reply"]) == [mb.STOP_TEXT]
        # уведомление — только второму админу, не тому, кто нажал
        assert [c.args[1] for c in ctl["tg"].call_args_list] == [str(ADMIN2_ID)]
        assert "Бот остановлен (кем: Anna (tg:999))" in ctl["tg"].call_args.args[2]

    async def test_stop_when_already_paused(self, ctl):
        ctl["store"]["bot_paused"] = "1"
        await mb.handle_update(_msg(mb.BTN_STOP))
        ctl["set"].assert_not_awaited()
        ctl["tg"].assert_not_awaited()
        assert "уже на паузе" in _texts(ctl["reply"])[0]

    async def test_stop_with_phone_still_blocks_lead(self, ctl, monkeypatch):
        """/stop <номер> — по-прежнему блок лида, не пауза бота."""
        block = AsyncMock(return_value=True)
        monkeypatch.setattr(db, "block_lead", block)
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "wa_5215512345678"}))
        await mb.handle_update(_msg("/stop 5215512345678"))
        block.assert_awaited_once()
        assert ctl["store"]["bot_paused"] == "0"
        ctl["set"].assert_not_awaited()

    @pytest.mark.parametrize("text", [mb.BTN_STOP, mb.BTN_START, mb.BTN_STATUS,
                                      "/stop_bot", "/start_bot", "/status"])
    async def test_stranger_ignored_silently(self, ctl, text):
        await mb.handle_update(_msg(text, uid=STRANGER_ID))
        ctl["reply"].assert_not_awaited()
        ctl["set"].assert_not_awaited()
        ctl["tg"].assert_not_awaited()
        assert ctl["store"]["bot_paused"] == "0"

    @pytest.mark.parametrize("flag", [None, "0", ""])
    async def test_start_closed_without_tg_resume(self, ctl, flag):
        ctl["store"]["bot_paused"] = "1"
        if flag is not None:
            ctl["store"]["tg_resume_enabled"] = flag
        await mb.handle_update(_msg("/start_bot"))
        assert _texts(ctl["reply"]) == [mb.RESUME_CLOSED_TEXT]
        ctl["set"].assert_not_awaited()
        assert ctl["store"]["bot_paused"] == "1"

    async def test_start_asks_confirmation_without_changing(self, ctl):
        ctl["store"].update(bot_paused="1", tg_resume_enabled="1")
        await mb.handle_update(_msg(mb.BTN_START))
        ctl["set"].assert_not_awaited()
        kb = ctl["reply"].call_args.args[2]["inline_keyboard"][0]
        assert kb[0]["callback_data"].startswith("bot:resume_yes:")
        assert kb[1]["callback_data"] == "bot:resume_no"
        assert [b["text"] for b in kb] == ["Да, включить", "Отмена"]

    async def test_confirm_yes_unpauses_and_notifies(self, ctl):
        ctl["store"].update(bot_paused="1", tg_resume_enabled="1")
        import golive

        async def activar(actor, now=None):
            ctl["store"]["bot_paused"] = "0"
        act = AsyncMock(side_effect=activar)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(golive, "activar", act)
            await mb.handle_update(_cb(_fresh_yes()))
        assert ctl["store"]["bot_paused"] == "0"
        act.assert_awaited_once()     # граница запуска и список — через golive (2026-10-26)
        assert "Бот включён" in _texts(ctl["reply"])[0]
        assert [c.args[1] for c in ctl["tg"].call_args_list] == [str(ADMIN2_ID)]
        ctl["edit"].assert_awaited_once()  # кнопки подтверждения убраны

    async def test_confirm_cancel_keeps_pause(self, ctl):
        ctl["store"].update(bot_paused="1", tg_resume_enabled="1")
        await mb.handle_update(_cb("bot:resume_no"))
        assert ctl["store"]["bot_paused"] == "1"
        ctl["set"].assert_not_awaited()
        assert "Отменено" in _texts(ctl["reply"])[0]

    async def test_confirm_yes_rechecks_flag(self, ctl):
        """Ключ закрыли между «Включить» и «Да» — не включаем."""
        ctl["store"].update(bot_paused="1", tg_resume_enabled="0")
        await mb.handle_update(_cb(_fresh_yes()))
        assert ctl["store"]["bot_paused"] == "1"
        assert _texts(ctl["reply"]) == [mb.RESUME_CLOSED_TEXT]

    @pytest.mark.parametrize("data", ["bot:resume_yes", "bot:resume_yes:1"])
    async def test_stale_or_unstamped_confirm_rejected(self, ctl, data):
        """Старая кнопка (или без метки времени) не включает бота."""
        ctl["store"].update(bot_paused="1", tg_resume_enabled="1")
        await mb.handle_update(_cb(data))
        assert ctl["store"]["bot_paused"] == "1"
        ctl["set"].assert_not_awaited()
        assert "устарело" in _texts(ctl["reply"])[0]

    async def test_confirm_from_stranger_rejected(self, ctl):
        ctl["store"].update(bot_paused="1", tg_resume_enabled="1")
        await mb.handle_update(_cb(_fresh_yes(), uid=STRANGER_ID))
        assert ctl["store"]["bot_paused"] == "1"
        ctl["set"].assert_not_awaited()

    async def test_start_when_already_running(self, ctl):
        ctl["store"].update(bot_paused="0", tg_resume_enabled="1")
        await mb.handle_update(_msg("/start_bot"))
        assert "уже включён" in _texts(ctl["reply"])[0]
        ctl["set"].assert_not_awaited()

    @pytest.mark.parametrize("text", [mb.BTN_STATUS, "/status"])
    async def test_status_read_only(self, ctl, text):
        ctl["store"].update(bot_paused="1", scheduler_enabled="0", event_active="1")
        await mb.handle_update(_msg(text))
        out = _texts(ctl["reply"])[0]
        assert "bot_paused = 1 (⏸ на паузе)" in out
        assert "scheduler_enabled = 0" in out
        assert "event_active = 1 (ивент вкл)" in out
        assert "Лидов в ручном режиме: 3" in out
        ctl["set"].assert_not_awaited()
