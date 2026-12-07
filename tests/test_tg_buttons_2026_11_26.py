"""Кнопки в Telegram-боте (решения владелицы 2026-11-26): интерес под приветствием, «поделиться
номером» под просьбой AI о номере, номер — в extra_data.contact_phone, AI видит, просил ли уже."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import agente_tools
import ai_conversation as rag
import db
import escalation
import main
import mini_api
import sender
import servicio
import tg_channel
import tg_keyboards as kb
from tests.test_tg_lead_2026_11_25 import _upd


@pytest.fixture(autouse=True)
def _clean_open():
    kb._open.clear()
    yield
    kb._open.clear()


# ===== подписи кнопок интереса понимает и код =====

def test_interest_labels_classified():
    assert servicio.interes(kb.INTEREST_LABELS[0]) == "event"
    assert servicio.interes(kb.INTEREST_LABELS[1]) == "agency"
    import interes
    assert interes.senales(kb.INTEREST_LABELS[2]) == (True, True)   # обе ветки → модель интереса


def test_keyboards_shape():
    assert kb.PHONE["keyboard"][0][0]["request_contact"] is True
    assert kb.INTEREST["one_time_keyboard"] and kb.PHONE["one_time_keyboard"]
    labels = [b["text"] for row in kb.INTEREST["keyboard"] for b in row]
    assert labels == list(kb.INTEREST_LABELS)


# ===== контакт от лида =====

class TestContact:
    def test_own_contact(self):
        nm = tg_channel.normalize_update(_upd(contact={"phone_number": "5215512345678", "user_id": 777,
                                                       "first_name": "Juan"}))
        assert nm.content_type == "text"
        assert nm.user_text == "[compartió su número: +5215512345678]"
        assert nm.media_info == {"contact_phone": "+5215512345678"}

    def test_plus_kept(self):
        nm = tg_channel.normalize_update(_upd(contact={"phone_number": "+5215512345678", "user_id": 777}))
        assert nm.media_info["contact_phone"] == "+5215512345678"

    def test_someone_elses_contact_not_saved(self):
        nm = tg_channel.normalize_update(_upd(contact={"phone_number": "5215500000000", "user_id": 999}))
        assert nm.user_text == "[compartió un contacto]" and not nm.media_info


# ===== номер, написанный текстом =====

@pytest.mark.parametrize("text,want", [
    ("mi whatsapp es 55 1234 5678", "5512345678"),
    ("+52 1 55 1234 5678", "+5215512345678"),
    ("(55) 1234-5678", "5512345678"),
    ("tengo 45 años y gano 30000", None),
    ("el 2026-12-09 a las 10", None),
    ("2026-11-26 10:30", None),
    ("26-11-2026 10", None),
    ("juan1234567890@gmail.com", None),
    ("mi correo juan5512345678@gmail.com y cel 55 8765 4321", "5587654321"),
    ("https://wa.me/5215512345678", None),
    ("", None),
])
def test_phone_in_text(text, want):
    assert kb.phone_in_text(text) == want


@pytest.mark.parametrize("text,want", [
    ("y me pasas tu whatsapp? por si se pierde el chat", True),
    ("cual es tu número?", True),
    ("me das tu celular?", True),
    ("como estas?", False),
    ("te escribo por whatsapp mañana", False),
    ("Anna escribe por WhatsApp", False),
    ("cual es tu nombre completo, tu email y tu whatsapp?", True),
    ("te mando el link del boleto", False),
])
def test_asks_phone(text, want):
    assert kb.asks_phone(text) is want


# ===== какая клавиатура к ответу =====

GREETING = {"rag_meta": {"fuentes": ["saludo"]}}
PLAIN = {"rag_meta": {"fuentes": ["agente"]}}


class TestForReply:
    def test_greeting_with_event_gets_interest(self):
        assert kb.for_reply("tg_1", {}, GREETING, ["¡Hola! 🤍"], event_vigente=True) is kb.INTEREST

    def test_greeting_rag_mode_marker(self):
        res = {"rag_meta": {"fuentes": ["greeting_hola"]}}
        assert kb.for_reply("tg_1", {}, res, ["¡Hola! 🤍"], event_vigente=True) is kb.INTEREST

    def test_other_greeting_ending_with_question_no_buttons(self):
        msgs = ["Hola, soy Anna 🤍", "Platícame de ti: ¿cómo te llamas y estás soltero?"]
        assert kb.for_reply("tg_1", {}, GREETING, msgs, event_vigente=True) is None

    def test_greeting_without_event_still_buttons(self):
        # 2026-12-07 (Рита): и без ближайшего ивента — «El evento» ведет в лист ожидания (guion_evento)
        assert kb.for_reply("tg_1", {}, GREETING, ["¡Hola! 🤍"], event_vigente=False) is kb.INTEREST

    def test_whatsapp_lead_never(self):
        assert kb.for_reply("wa_5215512345678", {}, GREETING, ["hola"], event_vigente=True) is None

    def test_ai_asks_phone_gets_phone_button(self):
        msgs = ["perfecto, gracias 😊", "y me pasas tu whatsapp? por si se pierde el chat 🤍"]
        assert kb.for_reply("tg_1", {}, PLAIN, msgs, event_vigente=True) is kb.PHONE

    def test_phone_known_no_button(self):
        lead = {"extra_data": {"contact_phone": "+525512345678"}}
        assert kb.for_reply("tg_1", lead, PLAIN, ["y tu whatsapp?"], event_vigente=True) is None

    def test_for_reply_is_pure(self):
        kb.for_reply("tg_1", {}, GREETING, ["hola"], event_vigente=True)
        assert kb._open == set()

    def test_for_send_removes_open(self):
        kb.sent("tg_1", kb.INTEREST)
        assert kb.for_send("tg_1", None) is kb.REMOVE
        kb.sent("tg_1", kb.REMOVE)
        assert kb.for_send("tg_1", None) is None

    def test_for_send_keeps_given(self):
        kb.sent("tg_1", kb.INTEREST)
        assert kb.for_send("tg_1", kb.PHONE) is kb.PHONE

    def test_for_send_wa_never(self):
        kb._open.add("wa_1")
        assert kb.for_send("wa_1", None) is None

    def test_pressed_button_nothing_to_remove(self):
        kb.sent("tg_1", kb.INTEREST)
        kb.closed("tg_1")
        assert kb.for_send("tg_1", None) is None

    def test_non_string_messages_ignored(self):
        assert kb.for_reply("tg_1", {}, PLAIN, [{"media": "x"}, "y tu whatsapp?"], event_vigente=True) is kb.PHONE


# ===== отправка =====

@pytest.mark.asyncio
class TestSend:
    async def test_send_text_with_markup(self, monkeypatch):
        call = AsyncMock(return_value={})
        monkeypatch.setattr(tg_channel, "_call", call)
        await tg_channel.send_text("tg_5", "hola", reply_markup=kb.PHONE)
        assert call.await_args.args[1]["reply_markup"] == kb.PHONE

    async def test_send_text_without_markup(self, monkeypatch):
        call = AsyncMock(return_value={})
        monkeypatch.setattr(tg_channel, "_call", call)
        await tg_channel.send_text("tg_5", "hola")
        assert "reply_markup" not in call.await_args.args[1]

    async def test_markup_survives_html_fallback(self, monkeypatch):
        call = AsyncMock(side_effect=[RuntimeError("Telegram sendMessage: 400 Bad Request: can't parse entities"), {}])
        monkeypatch.setattr(tg_channel, "_call", call)
        await tg_channel.send_text("tg_5", "hola", reply_markup=kb.PHONE)
        assert call.await_args_list[1].args[1]["reply_markup"] == kb.PHONE

    async def test_keyboard_only_on_last_bubble(self, monkeypatch):
        one = AsyncMock(return_value=True)
        monkeypatch.setattr(sender, "send_one", one)
        monkeypatch.setattr(sender, "_pause", AsyncMock())
        monkeypatch.setattr(sender, "render_bubbles", AsyncMock(side_effect=lambda m, p, a: list(m)))
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        sent = await sender.send("tg_5", ["uno", "dos", "tres"], keyboard=kb.INTEREST)
        assert sent == 3
        calls = one.await_args_list
        assert calls[0].kwargs == {} and calls[1].kwargs == {}
        assert calls[2].kwargs == {"reply_markup": kb.INTEREST}

    async def test_open_marked_only_after_success(self, monkeypatch):
        monkeypatch.setattr(sender, "send_one", AsyncMock(side_effect=[True, False]))
        monkeypatch.setattr(sender, "_pause", AsyncMock())
        monkeypatch.setattr(sender, "render_bubbles", AsyncMock(side_effect=lambda m, p, a: list(m)))
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        await sender.send("tg_5", ["uno", "dos"], keyboard=kb.INTEREST)
        assert "tg_5" not in kb._open          # последнее с клавиатурой не ушло

    async def test_interrupted_keeps_state_for_next_send(self, monkeypatch):
        one = AsyncMock(return_value=True)
        monkeypatch.setattr(sender, "send_one", one)
        monkeypatch.setattr(sender, "_pause", AsyncMock())
        monkeypatch.setattr(sender, "render_bubbles", AsyncMock(side_effect=lambda m, p, a: list(m)))
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        kb.sent("tg_5", kb.PHONE)                # у лида открыта «поделиться номером»
        monkeypatch.setattr(sender, "interrupted", lambda: True)
        await sender.send("tg_5", ["uno"])       # прервано — ничего не ушло
        assert "tg_5" in kb._open                # REMOVE не потерян — уйдёт со следующим
        monkeypatch.setattr(sender, "interrupted", lambda: False)
        await sender.send("tg_5", ["recordatorio"])   # напоминание/догон тоже убирает
        assert one.await_args.kwargs == {"reply_markup": kb.REMOVE} and "tg_5" not in kb._open

    async def test_no_keyboard_unchanged_calls(self, monkeypatch):
        one = AsyncMock(return_value=True)
        monkeypatch.setattr(sender, "send_one", one)
        monkeypatch.setattr(sender, "_pause", AsyncMock())
        monkeypatch.setattr(sender, "render_bubbles", AsyncMock(side_effect=lambda m, p, a: list(m)))
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        await sender.send("tg_5", ["uno"])
        assert one.await_args.args == ("tg_5", "uno") and one.await_args.kwargs == {}


# ===== сохранение номера =====

def _nm(text, media_info=None):
    return SimpleNamespace(phone="tg_5", user_text=text, media_info=media_info)


@pytest.mark.asyncio
class TestSavePhone:
    async def test_shared_overwrites(self, monkeypatch):
        save = AsyncMock()
        monkeypatch.setattr(db, "set_contact_phone", save)
        kb._open.add("tg_5")
        await main._save_tg_phone(_nm("[compartió su número: +52155]", {"contact_phone": "+52155"}))
        save.assert_awaited_once_with("tg_5", "+52155", overwrite=True)
        assert "tg_5" not in kb._open

    async def test_typed_only_if_missing(self, monkeypatch):
        save = AsyncMock()
        monkeypatch.setattr(db, "set_contact_phone", save)
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[
            {"direction": "outbound", "text": "y me pasas tu whatsapp?"}]))
        await main._save_tg_phone(_nm("mi cel 55 1234 5678"))
        save.assert_awaited_once_with("tg_5", "5512345678", overwrite=False)

    async def test_typed_after_ask_then_event_media_marker(self, monkeypatch):
        # просьба о номере, потом видео ивента (служебная отметка) — номер всё равно сохраняется
        save = AsyncMock()
        monkeypatch.setattr(db, "set_contact_phone", save)
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[
            {"direction": "inbound", "sender": "lead", "text": "🎉 El evento"},
            {"direction": "outbound", "sender": "anna", "text": "y me pasas tu whatsapp? por si se pierde el chat 🤍"},
            {"direction": "outbound", "sender": "anna", "text": "[video ивента отправлено 2026-12-09]"},
            {"direction": "inbound", "sender": "lead", "text": "55 1234 5678"}]))
        await main._save_tg_phone(_nm("55 1234 5678"))
        save.assert_awaited_once_with("tg_5", "5512345678", overwrite=False)

    async def test_ask_in_earlier_bubble_of_same_reply(self, monkeypatch):
        save = AsyncMock()
        monkeypatch.setattr(db, "set_contact_phone", save)
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[
            {"direction": "outbound", "sender": "anna", "text": "y tu whatsapp?"},
            {"direction": "outbound", "sender": "anna", "text": "te mando fotos del evento"},
            {"direction": "inbound", "sender": "lead", "text": "5512345678"}]))
        await main._save_tg_phone(_nm("5512345678"))
        save.assert_awaited_once()

    async def test_ask_two_replies_ago_not_counted(self, monkeypatch):
        save = AsyncMock()
        monkeypatch.setattr(db, "set_contact_phone", save)
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[
            {"direction": "outbound", "sender": "anna", "text": "y tu whatsapp?"},
            {"direction": "inbound", "sender": "lead", "text": "luego"},
            {"direction": "outbound", "sender": "anna", "text": "cuantos años tienes?"},
            {"direction": "inbound", "sender": "lead", "text": "5512345678"}]))
        await main._save_tg_phone(_nm("5512345678"))
        save.assert_not_awaited()

    async def test_typed_digits_without_ask_ignored(self, monkeypatch):
        save = AsyncMock()
        monkeypatch.setattr(db, "set_contact_phone", save)
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[
            {"direction": "outbound", "text": "cuantos años tienes?"},
            {"direction": "inbound", "text": "x"}]))
        await main._save_tg_phone(_nm("mi id es 5512345678"))
        save.assert_not_awaited()

    async def test_no_number_no_write(self, monkeypatch):
        save = AsyncMock()
        monkeypatch.setattr(db, "set_contact_phone", save)
        await main._save_tg_phone(_nm("hola"))
        save.assert_not_awaited()

    async def test_interest_tap_marks_closed(self, monkeypatch):
        monkeypatch.setattr(db, "set_contact_phone", AsyncMock())
        kb._open.add("tg_5")
        await main._save_tg_phone(_nm(kb.INTEREST_LABELS[0]))
        assert "tg_5" not in kb._open

    async def test_db_error_alerts(self, monkeypatch):
        monkeypatch.setattr(db, "set_contact_phone", AsyncMock(side_effect=RuntimeError("db down")))
        alert = AsyncMock()
        monkeypatch.setattr(escalation, "notify_error", alert)
        await main._save_tg_phone(_nm("x", {"contact_phone": "+52155"}))
        alert.assert_awaited_once()
        assert alert.await_args.args[0] == "main._save_tg_phone"


@pytest.mark.asyncio
class TestKeyboardKw:
    async def test_tg_greeting(self, monkeypatch):
        monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"event_active": "1",
                                                                         "event_date": "2099-01-01"}))
        assert await main._tg_keyboard_kw("tg_5", {}, GREETING, ["hola"]) == {"keyboard": kb.INTEREST}

    async def test_wa_no_settings_read(self, monkeypatch):
        gs = AsyncMock()
        monkeypatch.setattr(db, "get_settings", gs)
        assert await main._tg_keyboard_kw("wa_5215512345678", {}, GREETING, ["hola"]) == {}
        gs.assert_not_awaited()

    async def test_settings_error_no_keyboard(self, monkeypatch):
        monkeypatch.setattr(db, "get_settings", AsyncMock(side_effect=RuntimeError("x")))
        assert await main._tg_keyboard_kw("tg_5", {}, GREETING, ["hola"]) == {}


# ===== что видит AI =====

def _mem(salientes=()):
    return {"prior": [{"direction": "outbound", "sender": "bot", "text": t} for t in salientes]}


class TestWhatsappState:
    def test_whatsapp_lead_nothing(self):
        assert agente_tools._whatsapp({"phone": "wa_5215512345678"}, _mem(), "hola", "evento") == {}

    def test_ask_now_when_interest_known(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: [])
        w = agente_tools._whatsapp({"phone": "tg_5"}, _mem(), "el evento", "evento")
        assert w == {"falta": True, "veces_que_lo_pediste": 0, "pidelo_ahora": True}

    def test_not_yet_before_greeting_and_interest(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: [])
        assert agente_tools._whatsapp({"phone": "tg_5"}, _mem(), "hola", "sin_definir")["pidelo_ahora"] is False

    def test_ask_now_after_greeting_even_without_interest(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: [])
        mem = {**_mem(), "ya_hecho": {"presentacion": True}}
        assert agente_tools._whatsapp({"phone": "tg_5"}, mem, "busco algo", "sin_definir")["pidelo_ahora"] is True

    def test_fallback_phrase_triggers_button(self):
        assert kb.asks_phone(agente_tools.PIDE_WHATSAPP) and "?" in agente_tools.PIDE_WHATSAPP

    def test_asked_once_no_ask_now(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: ["y me pasas tu whatsapp?"])
        w = agente_tools._whatsapp({"phone": "tg_5"}, _mem(), "ok", "agencia")
        assert w["veces_que_lo_pediste"] == 1 and w["pidelo_ahora"] is False

    def test_known_number(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: [])
        lead = {"phone": "tg_5", "extra_data": {"contact_phone": "+52155"}}
        assert agente_tools._whatsapp(lead, _mem(), "ok", "agencia") == {"numero": "+52155"}

    def test_number_in_this_message_after_ask(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: ["y tu whatsapp?"])
        mem = {**_mem(), "ultimo_mensaje_anna": "y tu whatsapp?"}
        assert agente_tools._whatsapp({"phone": "tg_5"}, mem, "es 55 1234 5678", "agencia") == \
            {"numero": "5512345678"}

    def test_digits_without_ask_not_number(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: [])
        mem = {**_mem(), "ultimo_mensaje_anna": "cuantos años tienes?"}
        assert "numero" not in agente_tools._whatsapp({"phone": "tg_5"}, mem, "5512345678", "agencia")


# ===== CRM видит номер и email =====

def test_crm_detail_contact_phone_and_email():
    d = mini_api._serialize_lead_detail({"phone": "tg_5", "email": "a@b.mx",
                                         "extra_data": {"contact_phone": "+52155"}}, None, [])
    assert d["contactPhone"] == "+52155" and d["email"] == "a@b.mx"


def test_crm_detail_no_extra_data():
    d = mini_api._serialize_lead_detail({"phone": "tg_5", "extra_data": None}, None, [])
    assert d["contactPhone"] is None and d["email"] is None


# ===== вторая просьба — в её вопросе про имя и почту =====

class TestNombreEmail:
    def test_tg_no_phone_asked_once(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: ["y me pasas tu whatsapp?"])
        assert agente_tools.nombre_email_texto({"phone": "tg_5"}, {}, "si") == servicio.NOMBRE_EMAIL_WHATSAPP

    def test_tg_asked_twice_plain(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: ["y tu whatsapp?", "tu whatsapp?"])
        assert agente_tools.nombre_email_texto({"phone": "tg_5"}, {}, "si") == servicio.NOMBRE_EMAIL

    def test_tg_has_phone_plain(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: [])
        lead = {"phone": "tg_5", "extra_data": {"contact_phone": "+52155"}}
        assert agente_tools.nombre_email_texto(lead, {}, "si") == servicio.NOMBRE_EMAIL

    def test_wa_plain(self, monkeypatch):
        monkeypatch.setattr(rag, "_salientes", lambda mem, n=None: [])
        assert agente_tools.nombre_email_texto({"phone": "wa_5215512345678"}, {}, "si") == servicio.NOMBRE_EMAIL

    def test_variant_recognized_as_name_email_question(self):
        # разбор ответа «имя и почта» узнаёт и новый вопрос (agente/agenda/ai_conversation — endswith)
        assert servicio.NOMBRE_EMAIL_WHATSAPP.endswith((servicio.NOMBRE_EMAIL, servicio.NOMBRE_EMAIL_WHATSAPP))
        assert kb.asks_phone(servicio.NOMBRE_EMAIL_WHATSAPP)


# ===== ивент без времени: дата всё равно есть =====

def test_event_card_date_without_time():
    import interes
    s = {"event_active": "1", "event_date": "2099-12-09", "event_address": "Cancún", "event_start": ""}
    card = interes.tarjeta_evento(s)
    assert "diciembre" in card["cuando"]
    assert "hora" in card and card["lugar"] == "Cancún"


def test_event_card_with_time_no_hora_note():
    import interes
    s = {"event_active": "1", "event_date": "2099-12-09", "event_address": "Cancún", "event_start": "8:30 PM"}
    card = interes.tarjeta_evento(s)
    assert "8:30 PM" in card["cuando"] and "hora" not in card


# ===== Google-таблица анкет: телефон лида из Telegram =====

@pytest.mark.asyncio
class TestAnketaPhone:
    async def _run(self, monkeypatch, phone, lead):
        import actions
        import funnel
        import gcal
        from config import settings
        monkeypatch.setattr(settings, "google_sheet_id", "sheet-test")
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
        monkeypatch.setattr(funnel, "anketa_ready_to_save", lambda l: True)
        monkeypatch.setattr(db, "anketa_saved", AsyncMock(return_value=False))
        monkeypatch.setattr(db, "mark_anketa_saved", AsyncMock())
        row = AsyncMock()
        monkeypatch.setattr(gcal, "append_anketa_row", row)
        await actions.save_anketa_if_complete(phone)
        return row.await_args.args[2]

    async def test_tg_with_shared_phone(self, monkeypatch):
        lead = {"phone": "tg_1009982311", "name": "Juan", "extra_data": {"contact_phone": "+52 55 1234 5678"}}
        assert await self._run(monkeypatch, "tg_1009982311", lead) == "+525512345678"

    async def test_tg_without_phone_empty_not_telegram_id(self, monkeypatch):
        lead = {"phone": "tg_1009982311", "name": "Juan"}
        assert await self._run(monkeypatch, "tg_1009982311", lead) == ""

    async def test_wa_unchanged(self, monkeypatch):
        lead = {"phone": "wa_5215512345678", "name": "Juan"}
        assert await self._run(monkeypatch, "wa_5215512345678", lead) == "+5215512345678"


# ===== найти лида без номера: @username и ссылка на профиль =====

class TestTelegramProfile:
    def test_username_of(self):
        assert tg_channel.username_of(_upd(text="hola")) == "juanp"

    def test_username_absent(self):
        u = _upd(text="hola")
        u["message"]["from"].pop("username")
        assert tg_channel.username_of(u) is None

    def test_username_garbage_rejected(self):
        u = _upd(text="hola")
        u["message"]["from"]["username"] = "a b<script>"
        assert tg_channel.username_of(u) is None

    def test_profile_url(self):
        assert tg_channel.profile_url("tg_777", "juanp") == "https://t.me/juanp"
        assert tg_channel.profile_url("tg_777", None) == "tg://user?id=777"

    def test_crm_detail_profile(self):
        d = mini_api._serialize_lead_detail({"phone": "tg_777", "extra_data": {"tg_username": "juanp"}}, None, [])
        assert d["telegramUsername"] == "juanp" and d["telegramUrl"] == "https://t.me/juanp"

    def test_crm_detail_profile_by_id(self):
        d = mini_api._serialize_lead_detail({"phone": "tg_777"}, None, [])
        assert d["telegramUsername"] is None and d["telegramUrl"] == "tg://user?id=777"

    def test_crm_detail_wa_none(self):
        d = mini_api._serialize_lead_detail({"phone": "wa_5215512345678"}, None, [])
        assert d["telegramUrl"] is None

    def test_alert_link_with_username_and_phone(self):
        lead = {"phone": "tg_777", "extra_data": {"tg_username": "juanp", "contact_phone": "+52155"}}
        t = escalation._wa_link("tg_777", lead)
        assert "t.me/juanp" in t and "+52155" in t and escalation.TG_CHAT_HINT in t

    def test_alert_link_no_id_link_in_alert(self):
        # ссылку по id в алерт не ставим (приватность может уронить сообщение)
        assert "tg://" not in escalation._wa_link("tg_777", {"phone": "tg_777"})

    def test_alert_link_wa_unchanged(self):
        assert escalation._wa_link("wa_5215512345678", {}) == "https://wa.me/5215512345678"


@pytest.mark.asyncio
class TestSaveUsername:
    async def test_saved(self, monkeypatch):
        s = AsyncMock()
        monkeypatch.setattr(db, "set_tg_username", s)
        await main._save_tg_username("tg_777", "juanp")
        s.assert_awaited_once_with("tg_777", "juanp")

    async def test_none_no_write(self, monkeypatch):
        s = AsyncMock()
        monkeypatch.setattr(db, "set_tg_username", s)
        await main._save_tg_username("tg_777", None)
        s.assert_not_awaited()

    async def test_error_swallowed(self, monkeypatch):
        monkeypatch.setattr(db, "set_tg_username", AsyncMock(side_effect=RuntimeError("db")))
        await main._save_tg_username("tg_777", "juanp")   # не бросает


def test_event_card_next_note_and_hora_wording():
    import interes
    s = {"event_active": "1", "event_date": "2099-12-09", "event_address": "Cancún", "event_start": "",
         "event_next_note": "El siguiente evento es en enero en CDMX."}
    card = interes.tarjeta_evento(s)
    assert card["si_no_puede_ir"] == "El siguiente evento es en enero en CDMX."
    assert "confirm" not in card["hora"]          # самопроверка ловит «te la confirmo» как обещание часа


def test_event_card_no_next_note_key_absent():
    import interes
    card = interes.tarjeta_evento({"event_active": "1", "event_date": "2099-12-09", "event_address": "CDMX",
                                   "event_start": "8:30 PM"})
    assert "si_no_puede_ir" not in card


def test_event_next_note_reaches_agent_settings():
    import memory
    assert "event_next_note" in memory.EVENT_KEYS


# ===== «Начать» и кнопки — ответ без минутного ожидания =====

def _tgnm(text, media_info=None, channel="telegram"):
    return SimpleNamespace(channel=channel, user_text=text, media_info=media_info)


@pytest.mark.parametrize("nm,quick", [
    (_tgnm("Hola", {"is_start": True}), True),
    (_tgnm(kb.INTEREST_LABELS[1]), True),
    (_tgnm("[compartió su número: +52155]", {"contact_phone": "+52155"}), True),
    (_tgnm("hola, busco pareja"), False),
    (_tgnm("Hola", {"is_start": True}, channel="whatsapp"), False),
])
def test_tg_no_more_coming(nm, quick):
    assert main._tg_no_more_coming(nm) is quick


def test_start_marked():
    nm = tg_channel.normalize_update(_upd(text="/start"))
    assert nm.user_text == "Hola" and nm.media_info.get("is_start") is True


def test_plain_hola_not_start():
    nm = tg_channel.normalize_update(_upd(text="hola"))
    assert not (nm.media_info or {}).get("is_start")


# ===== описание ивента, ссылка без ссылки, номер после видео =====

GE = {"greeting_event": {"contenido_es": (
    "Hola, soy Anna, fundadora de Match Match Agency 🤍\n\n"
    "El [event_weekday] [event_date] tenemos Slavic-Latino Connect Night en [event_address]: una noche para "
    "conocer en persona a mujeres eslavas solteras que buscan una relación seria. [event_theme_phrase]\n\n"
    "Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍")}}
EV = {"event_active": "1", "event_date": "2099-12-09", "event_address": "Cancún", "event_theme_phrase": ""}


class TestDescripcionEvento:
    def _mem(self, prior=(), presentacion=True):
        return {"by_id": GE, "ya_hecho": {"presentacion": presentacion},
                "prior": [{"direction": "outbound", "sender": "anna", "text": t} for t in prior]}

    def test_description_rendered_once(self):
        d = agente_tools.descripcion_evento({}, self._mem(), "evento", EV)
        assert len(d) == 1 and "Slavic-Latino Connect Night en Cancún" in d[0]
        assert "conocer en persona" in d[0] and "[" not in d[0] and "Platícame" not in d[0]

    def test_not_for_agency_route(self):
        assert agente_tools.descripcion_evento({}, self._mem(), "servicio", EV) == []

    def test_not_before_greeting(self):
        assert agente_tools.descripcion_evento({}, self._mem(presentacion=False), "evento", EV) == []

    def test_not_twice(self):
        mem = self._mem(prior=["El miércoles tenemos Slavic-Latino Connect Night en Cancún: una noche…"])
        assert agente_tools.descripcion_evento({}, mem, "evento", EV) == []

    def test_not_when_event_past(self):
        assert agente_tools.descripcion_evento({}, self._mem(), "evento", {**EV, "event_date": "2000-01-01"}) == []


class TestSinPagina:
    def test_drops_page_sentence_without_url(self):
        out = agente_tools.sin_pagina_sin_link(
            ["el evento es el 9 de diciembre 😊 en la pagina del boleto puedes ver fotos y videos.", "y tu whatsapp?"])
        assert out == ["el evento es el 9 de diciembre 😊", "y tu whatsapp?"]

    def test_keeps_when_url_present(self):
        msgs = ["en la pagina del boleto ves todo:", "https://www.rusaencdmx.com/x"]
        assert agente_tools.sin_pagina_sin_link(msgs) == msgs

    def test_bubble_only_page_removed(self):
        assert agente_tools.sin_pagina_sin_link(["te paso el link del boleto luego.", "ok"]) == ["ok"]

    def test_call_link_promise_kept(self):
        msgs = ["Listo, en un ratito te mando el link 🤍"]
        assert agente_tools.sin_pagina_sin_link(msgs) == msgs


class TestPreguntaAlFinal:
    def test_phone_ask_moves_after_media(self):
        r = {"messages": ["descripcion", "anketa", "y me pasas tu whatsapp?"], "send_event_video": True}
        agente_tools.pregunta_al_final(r)
        assert r["messages"] == ["descripcion", "anketa"] and r["after_media"] == ["y me pasas tu whatsapp?"]

    def test_no_media_unchanged(self):
        r = {"messages": ["a", "y me pasas tu whatsapp?"]}
        agente_tools.pregunta_al_final(r)
        assert r["messages"] == ["a", "y me pasas tu whatsapp?"] and "after_media" not in r

    def test_only_bubble_stays(self):
        r = {"messages": ["y me pasas tu whatsapp?"], "send_event_photo": True}
        agente_tools.pregunta_al_final(r)
        assert r["messages"] == ["y me pasas tu whatsapp?"]


# ===== живой тест 2026-11-26: «si» на «eres soltero?», смайлики подряд =====

@pytest.mark.parametrize("texto,ultimo,want", [
    ("si", "gracias! 😊 eres soltero?", True),
    ("Sí", "y estás soltero?", True),
    ("si soy soltero", "eres soltero?", True),
    ("claro", "eres soltero?", True),
    ("si", "cuantos años tienes?", False),
    ("no", "eres soltero?", False),
    ("si pero tengo novia", "eres soltero?", False),
    ("si, 35 años, abogado y vivo en cdmx con mi familia", "eres soltero?", False),
])
def test_si_a_soltero(texto, ultimo, want):
    assert agente_tools.si_a_soltero(texto, ultimo) is want


def _mem_turno(*bot_texts):
    prior = [{"direction": "inbound", "sender": "lead", "text": "hola"}]
    prior += [{"direction": "outbound", "sender": "anna", "text": t} for t in bot_texts]
    return {"prior": prior}


def test_no_emoji_after_emoji_turn():
    out = agente_tools.sin_emoji_seguido(["muy bien 😊 y a que te dedicas?"], _mem_turno("gracias! 😊"))
    assert out == ["muy bien y a que te dedicas?"]


def test_emoji_ok_after_plain_turn():
    msgs = ["muy bien 😊 y a que te dedicas?"]
    assert agente_tools.sin_emoji_seguido(msgs, _mem_turno("gracias, y tu edad?")) == msgs


def test_emoji_only_bubble_dropped():
    assert agente_tools.sin_emoji_seguido(["😊", "ok"], _mem_turno("hola 🤍")) == ["ok"]


# ===== аудит 2026-11-26, этап 0 =====

@pytest.mark.parametrize("texto,ultimo,want", [
    ("si", "es una noche para solteros, quieres ir?", False),     # «да» на приглашение — не «холост»
    ("si", "Platicame de ti - eres soltero? tu edad? a que te dedicas?", True),
    ("si", "y estas soltero ahorita?", True),
])
def test_si_a_soltero_only_when_asked_about_him(texto, ultimo, want):
    assert agente_tools.si_a_soltero(texto, ultimo) is want


@pytest.mark.parametrize("frase,want", [
    ("nos vemos en el evento", True),
    ("te confirmo en cuanto tenga la direccion del evento", True),
    ("nos vemos el 9 en cancun", True),
    ("nos vemos en la llamada del lunes", False),
    ("te confirmo la hora de la llamada", False),
    ("perfecto, te agendo", False),
])
def test_sobre_evento(frase, want):
    assert agente_tools.sobre_evento(frase) is want


def test_prompt_and_literals_without_emojis():
    import re
    emo = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
    prompt = open("anna_prompt_agente_tools.md", encoding="utf-8").read()
    assert not emo.search(prompt)
    for x in (agente_tools.NO_SE_AGENDADA, agente_tools.NO_SE_EVENTO, agente_tools.NO_SE_PREGUNTA):
        assert not emo.search(x)


# ===== не больше одного смайлика на ответ (владелица 2026-11-26) =====

def test_un_emoji_keeps_first_only():
    assert sender.un_emoji(["¡Hola! 🤍", "conviene más. 😉 Puedo", "correctas. ❤️"]) == \
        ["¡Hola! 🤍", "conviene más. Puedo", "correctas."]


def test_un_emoji_skin_tone_and_flags():
    assert sender.un_emoji(["👩🏼 30 mujeres", "📍 Polanco"]) == ["👩🏼 30 mujeres", "Polanco"]
    assert sender.un_emoji(["Rusia 🇷🇺 y más 😊"]) == ["Rusia 🇷🇺 y más 😊"]       # флаг — не смайлик


def test_un_emoji_never_empty_and_drops_emoji_only_bubble():
    assert sender.un_emoji(["hola 😊", "🤍", "ok"]) == ["hola 😊", "ok"]
    assert sender.un_emoji(["😊"]) == ["😊"]


@pytest.mark.asyncio
async def test_send_applies_emoji_cap(monkeypatch):
    one = AsyncMock(return_value=True)
    monkeypatch.setattr(sender, "send_one", one)
    monkeypatch.setattr(sender, "_pause", AsyncMock())
    monkeypatch.setattr(sender, "render_bubbles", AsyncMock(side_effect=lambda m, p, a: list(m)))
    monkeypatch.setattr(db, "save_outbound", AsyncMock())
    await sender.send("tg_5", ["hola 🤍", "que tal 😊"])
    assert [c.args[1] for c in one.await_args_list] == ["hola 🤍", "que tal"]
