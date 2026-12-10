"""Бот «Лиды» по-английски для тех, у кого в CRM включен EN (Рита, 2026-12-10), без ИИ — словарь
textos_en/manager_bot.py.

Гоняем настоящие handle_update → _reply/_answer_callback/_edit_reply_markup/_send_photo, подменяем только httpx
(ловим, что ушло бы в Telegram) и данные (db/actions/main). Два админа: EN_ID (английский в CRM) и RU_ID (русский).
- EN: ни в тексте, ни в кнопках, ни во всплывающей подсказке нет кириллицы (textos_en.faltan).
- RU: ровно тот же русский, что был до перевода (сравниваем с прогоном, где перевод выключен).
"""
from __future__ import annotations

import time
from unittest.mock import AsyncMock

import httpx
import pytest

import actions
import db
import escalation
import main
import manager_bot as mb
import post_call
import textos_en
from config import settings

EN_ID = 777
RU_ID = 999
PH = "wa_5215512345678"
SENT: list[tuple[str, str, dict]] = []   # (кому: chat_id или "cb", метод Telegram, payload)


class _Resp:
    status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"ok": True}


class _FakeClient:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, **k):
        json = json or {}
        SENT.append((str(json["chat_id"]) if "chat_id" in json else "cb", url.rsplit("/", 1)[-1], json))
        return _Resp()


@pytest.fixture(autouse=True)
def _io(monkeypatch):
    SENT.clear()
    monkeypatch.setattr(textos_en, "_cache", None)   # все части словаря заново, с диска (escalation, digest, …)
    monkeypatch.setattr(settings, "tg_manager_admin_ids", f"{RU_ID},{EN_ID}")
    monkeypatch.setattr(settings, "tg_manager_bot_token", "TEST")
    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    async def lang_of(tg_id):
        return "en" if tg_id is not None and int(tg_id) == EN_ID else "ru"
    monkeypatch.setattr(post_call, "lang_of", lang_of)
    monkeypatch.setattr(post_call, "on_text", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())


def _msg(text: str, uid: int) -> dict:
    return {"message": {"text": text, "from": {"id": uid, "first_name": "X"}, "chat": {"id": uid}}}


def _cb(data: str, uid: int) -> dict:
    return {"callback_query": {"id": "cbid", "data": data, "from": {"id": uid, "username": "rita"},
                               "message": {"message_id": 555, "chat": {"id": uid}}}}


def _strings(payload: dict) -> list[str]:
    out = [payload[k] for k in ("text", "caption") if payload.get(k)]
    kb = payload.get("reply_markup") or {}
    for row in (kb.get("inline_keyboard") or []) + (kb.get("keyboard") or []):
        out += [b.get("text", "") for b in row]
    return out


async def _run(update: dict, uid: int) -> list[tuple[str, str, dict]]:
    """Прогнать update и вернуть то, что ушло этому человеку (его чат + подсказки на кнопке)."""
    SENT.clear()
    await mb.handle_update(update)
    return [s for s in SENT if s[0] in (str(uid), "cb")]


# ===== Данные для сценариев =====

def _settings(monkeypatch, **vals):
    async def get_settings(keys):
        return {k: vals.get(k) for k in keys}
    monkeypatch.setattr(db, "get_settings", get_settings)
    monkeypatch.setattr(db, "set_setting", AsyncMock())
    monkeypatch.setattr(db, "get_setting", AsyncMock(side_effect=lambda k: vals.get(k)))


def _lead(monkeypatch, lead=None, photos=None, history=None):
    lead = lead if lead is not None else {
        "phone": PH, "whatsapp_name": "Juan", "funnel_stage": "photo_pending", "mode": "auto",
        "age": 41, "is_single": True, "city": "CDMX", "profession": "abogado",
        "extra_data": {"red_pendiente": {"red": "instagram.com/juan"}},
    }
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
    monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=history if history is not None else [
        {"sender": "lead", "direction": "inbound", "text": "hola, quiero info"},
        {"sender": "anna", "direction": "outbound", "text": "Hola Juan!"},
        {"sender": "manager", "direction": "outbound", "text": None},
    ]))
    monkeypatch.setattr(db, "is_whitelisted", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "get_lead_photos", AsyncMock(return_value=photos if photos is not None else [
        {"storage_url": "https://x/1.jpg", "vision_verdict": "ok"},
        {"storage_url": "https://x/2.jpg", "vision_verdict": "retry"},
    ]))


def _nothing(monkeypatch):
    pass


def _status(monkeypatch):
    _settings(monkeypatch, bot_paused="1", scheduler_enabled="0", event_active="1", reply_mode="rag")
    monkeypatch.setattr(db, "count_manual_leads", AsyncMock(return_value=3))
    monkeypatch.setattr(db, "get_daily_amount", AsyncMock(return_value=6.2))


def _status_running(monkeypatch):
    _settings(monkeypatch, bot_paused="0", scheduler_enabled="1", event_active="0")
    monkeypatch.setattr(db, "count_manual_leads", AsyncMock(return_value=0))
    monkeypatch.setattr(db, "get_daily_amount", AsyncMock(side_effect=RuntimeError("db")))


def _running(monkeypatch):
    _settings(monkeypatch, bot_paused="0", tg_resume_enabled="1")


def _paused_open(monkeypatch):
    _settings(monkeypatch, bot_paused="1", tg_resume_enabled="1")
    import golive
    monkeypatch.setattr(golive, "activar", AsyncMock())


def _paused_closed(monkeypatch):
    _settings(monkeypatch, bot_paused="1", tg_resume_enabled="0")


def _leads(monkeypatch):
    monkeypatch.setattr(db, "list_active_leads", AsyncMock(return_value=[
        {"phone": PH, "whatsapp_name": "Juan", "funnel_stage": "qualified", "mode": "manual"},
        {"phone": "wa_5215500000000", "funnel_stage": "pitched"},
        {"phone": "wa_5215500000001", "name": "Luis", "funnel_stage": "videocall_set"},
    ]))


def _no_leads(monkeypatch):
    monkeypatch.setattr(db, "list_active_leads", AsyncMock(return_value=[]))


def _lead_card(monkeypatch):
    _lead(monkeypatch)


def _lead_card_stopped(monkeypatch):
    _lead(monkeypatch, lead={"phone": PH, "funnel_stage": "rejected", "do_not_contact": True,
                             "is_single": False}, photos=[], history=[])


def _lead_card_manual(monkeypatch):
    _lead(monkeypatch, lead={"phone": PH, "name": "Pedro", "funnel_stage": "client_agency", "mode": "manual"},
          photos=[{"storage_url": "https://x/1.jpg"}, {"storage_url": "https://x/3.jpg"}])


def _no_lead(monkeypatch):
    _lead(monkeypatch)
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=None))
    monkeypatch.setattr(db, "set_manual", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "resume_lead", AsyncMock(return_value=False))


def _modes(monkeypatch):
    _lead(monkeypatch, lead={"phone": PH, "funnel_stage": "qualifying", "do_not_contact": False})
    monkeypatch.setattr(db, "set_manual", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "resume_lead", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "block_lead", AsyncMock())
    monkeypatch.setattr(main, "continuar_en_fondo", lambda phone: None)
    monkeypatch.setattr(main, "que_espera", AsyncMock(return_value="nada"))


def _release_espera(espera):
    def setup(monkeypatch):
        _modes(monkeypatch)
        monkeypatch.setattr(main, "que_espera", AsyncMock(return_value=espera))
    return setup


def _clients(monkeypatch):
    monkeypatch.setattr(db, "add_to_whitelist", AsyncMock())
    monkeypatch.setattr(db, "remove_from_whitelist", AsyncMock())
    monkeypatch.setattr(db, "list_whitelist", AsyncMock(return_value=[
        {"phone": PH, "reason": "VIP since August"}, {"phone": "wa_5215500000002"}]))


def _clients_bad(monkeypatch):
    monkeypatch.setattr(db, "add_to_whitelist", AsyncMock(side_effect=ValueError("bad")))
    monkeypatch.setattr(db, "list_whitelist", AsyncMock(return_value=[]))


def _event(monkeypatch):
    _settings(monkeypatch, event_active="1", event_date="2026-12-20", event_time="20:30",
              event_address="Av. Reforma 123", event_link="https://pay", invitation_url="https://img",
              invitation_ready="1")


def _event_empty(monkeypatch):
    _settings(monkeypatch)


def _foto(st):
    def setup(monkeypatch):
        monkeypatch.setattr(actions, "decidir_foto", AsyncMock(return_value=st))
    return setup


def _red(res):
    def setup(monkeypatch):
        monkeypatch.setattr(actions, "aprobar_red", AsyncMock(return_value=res))
        monkeypatch.setattr(actions, "pedir_foto_tras_red", AsyncMock(return_value=res))
    return setup


def _payment(service):
    def setup(monkeypatch):
        _lead(monkeypatch, lead={"phone": PH, "selected_service": service})
        monkeypatch.setattr(actions, "confirm_payment", AsyncMock())
    return setup


def _encuesta(enabled, fecha="2026-12-20", first=True):
    def setup(monkeypatch):
        import encuesta
        _settings(monkeypatch, event_date=fecha, **{encuesta.KEY: enabled})
        monkeypatch.setattr(encuesta, "excluir", AsyncMock())
        monkeypatch.setattr(encuesta, "confirmar", AsyncMock(return_value=first))
        monkeypatch.setattr(encuesta, "lista_final", AsyncMock(return_value=[{}, {}, {}]))
    return setup


def _fails(monkeypatch):
    monkeypatch.setattr(db, "list_active_leads", AsyncMock(side_effect=RuntimeError("db")))
    monkeypatch.setattr(actions, "decidir_foto", AsyncMock(side_effect=RuntimeError("db")))


def _btn(ru: str):
    """Нажатие нижней кнопки: у EN-человека подпись английская, у RU — русская."""
    return lambda uid: _msg(textos_en.traducir(ru) if uid == EN_ID else ru, uid)


def _cmd(text: str):
    return lambda uid: _msg(text, uid)


def _press(data: str):
    return lambda uid: _cb(data, uid)


_FRESH = lambda uid: _cb(f"bot:resume_yes:{int(time.time())}", uid)  # noqa: E731

SCENARIOS = {
    # команды
    "help": (_nothing, _cmd("/help")),
    "start": (_nothing, _cmd("/start")),
    "plain_text": (_nothing, _cmd("hola")),
    "unknown_cmd": (_nothing, _cmd("/foo")),
    "crm": (_nothing, _cmd("/crm")),
    "leads": (_leads, _cmd("/leads")),
    "leads_stage": (_leads, _cmd("/leads qualified")),
    "leads_empty": (_no_leads, _cmd("/leads")),
    "lead_card": (_lead_card, _cmd(f"/lead {PH}")),
    "lead_card_stopped": (_lead_card_stopped, _cmd(f"/lead {PH}")),
    "lead_card_manual": (_lead_card_manual, _cmd(f"/lead {PH}")),
    "lead_not_found": (_no_lead, _cmd(f"/lead {PH}")),
    "lead_no_args": (_nothing, _cmd("/lead")),
    "lead_bad_number": (_nothing, _cmd("/lead abc")),
    "takeover": (_modes, _cmd(f"/takeover {PH}")),
    "takeover_no_args": (_nothing, _cmd("/takeover")),
    "takeover_not_found": (_no_lead, _cmd(f"/takeover {PH}")),
    "release": (_modes, _cmd(f"/release {PH}")),
    "release_no_args": (_nothing, _cmd("/release")),
    "stop_lead": (_modes, _cmd(f"/stop {PH}")),
    "stop_lead_no_args": (_nothing, _cmd("/stop")),
    "stop_lead_not_found": (_no_lead, _cmd(f"/stop {PH}")),
    "client_add": (_clients, _cmd(f"/client_add {PH} VIP")),
    "client_add_no_args": (_clients, _cmd("/client_add")),
    "client_add_bad": (_clients_bad, _cmd("/client_add abc VIP")),
    "client_remove": (_clients, _cmd(f"/client_remove {PH}")),
    "client_remove_no_args": (_clients, _cmd("/client_remove")),
    "clients": (_clients, _cmd("/clients")),
    "clients_empty": (_clients_bad, _cmd("/clients")),
    "event": (_event, _cmd("/event")),
    "event_empty": (_event_empty, _cmd("/event")),
    "set_event": (_event_empty, _cmd("/set_event 2026-12-20 20:30 | Av. Reforma 123, CDMX")),
    "set_event_no_pipe": (_event_empty, _cmd("/set_event 2026-12-20")),
    "set_event_bad_date": (_event_empty, _cmd("/set_event 20-12-2026 20:30 | Av. Reforma")),
    "set_event_no_address": (_event_empty, _cmd("/set_event 2026-12-20 20:30 |")),
    "set_event_no_time": (_event_empty, _cmd("/set_event 2026-12-20 | Av. Reforma")),
    "event_off": (_event_empty, _cmd("/event_off")),
    "set_event_link": (_event_empty, _cmd("/set_event_link https://pay.me")),
    "set_event_link_bad": (_event_empty, _cmd("/set_event_link pay")),
    "set_course_link": (_event_empty, _cmd("/set_course_link https://curso")),
    "set_course_link_bad": (_event_empty, _cmd("/set_course_link")),
    "set_invitation": (_event_empty, _cmd("/set_invitation https://img")),
    "set_invitation_bad": (_event_empty, _cmd("/set_invitation img")),
    "set_invitation_no_args": (_event_empty, _cmd("/set_invitation")),
    "invitation_on": (_event, _cmd("/invitation_on")),
    "invitation_on_no_url": (_event_empty, _cmd("/invitation_on")),
    "invitation_off": (_event_empty, _cmd("/invitation_off")),
    "command_fails": (_fails, _cmd("/leads")),
    # нижние кнопки управления и /status
    "status_btn": (_status, _btn(mb.BTN_STATUS)),
    "status_cmd_running": (_status_running, _cmd("/status")),
    "stop_btn": (_running, _btn(mb.BTN_STOP)),
    "stop_btn_already": (_paused_closed, _btn(mb.BTN_STOP)),
    "start_btn_closed": (_paused_closed, _btn(mb.BTN_START)),
    "start_btn_running": (_running, _btn(mb.BTN_START)),
    "start_btn_confirm": (_paused_open, _btn(mb.BTN_START)),
    # подтверждение включения
    "resume_no": (_paused_open, _press("bot:resume_no")),
    "resume_old": (_paused_open, _press("bot:resume_yes:1")),
    "resume_bad": (_paused_open, _press("bot:zzz")),
    "resume_yes": (_paused_open, _FRESH),
    "resume_yes_closed": (_paused_closed, _FRESH),
    "resume_yes_running": (_running, _FRESH),
    # кнопки под алертами и карточкой
    "cb_takeover": (_modes, _press(f"mb:takeover:{PH}")),
    "cb_takeover_not_found": (_no_lead, _press(f"mb:takeover:{PH}")),
    "cb_release": (_modes, _press(f"mb:release:{PH}")),
    "cb_release_viejo": (_release_espera("viejo"), _press(f"mb:release:{PH}")),
    "cb_release_foto": (_release_espera("foto"), _press(f"mb:release:{PH}")),
    "cb_release_not_found": (_no_lead, _press(f"mb:release:{PH}")),
    "cb_block": (_modes, _press(f"mb:block:{PH}")),
    "cb_block_not_found": (_no_lead, _press(f"mb:block:{PH}")),
    "cb_card": (_lead_card, _press(f"mb:card:{PH}")),
    "cb_photo_ok": (_foto("ok"), _press(f"mb:photo_ok:{PH}")),
    "cb_photo_retry": (_foto("ok"), _press(f"mb:photo_retry:{PH}")),
    "cb_photo_reject": (_foto("ok"), _press(f"mb:photo_reject:{PH}")),
    "cb_photo_ya": (_foto("ya"), _press(f"mb:photo_ok:{PH}")),
    "cb_photo_stop": (_foto("stop"), _press(f"mb:photo_ok:{PH}")),
    "cb_photo_no_lead": (_foto("no_lead"), _press(f"mb:photo_ok:{PH}")),
    "cb_photo_error": (_foto("error"), _press(f"mb:photo_ok:{PH}")),
    "cb_photo_fails": (_fails, _press(f"mb:photo_ok:{PH}")),
    "cb_red_ok": (_red("ok"), _press(f"mb:red_ok:{PH}")),
    "cb_red_ok_manual": (_red("manual"), _press(f"mb:red_ok:{PH}")),
    "cb_red_ok_error": (_red("error"), _press(f"mb:red_ok:{PH}")),
    "cb_red_ok_ya": (_red("ya"), _press(f"mb:red_ok:{PH}")),
    "cb_red_ok_stop": (_red("stop"), _press(f"mb:red_ok:{PH}")),
    "cb_red_ok_no_lead": (_red("no_lead"), _press(f"mb:red_ok:{PH}")),
    "cb_red_foto": (_red("ok"), _press(f"mb:red_foto:{PH}")),
    "cb_red_foto_manual": (_red("manual"), _press(f"mb:red_foto:{PH}")),
    "cb_red_foto_error": (_red("error"), _press(f"mb:red_foto:{PH}")),
    "cb_red_foto_ya": (_red("ya"), _press(f"mb:red_foto:{PH}")),
    "cb_payment_ask": (_payment(None), _press(f"mb:payment_ok:{PH}")),
    "cb_payment_ok": (_payment("event"), _press(f"mb:payment_ok:{PH}")),
    "cb_payment_not_found": (_no_lead, _press(f"mb:payment_ok:{PH}")),
    "cb_payment_event": (_payment(None), _press(f"mb:payment_event:{PH}")),
    "cb_payment_client": (_payment(None), _press(f"mb:payment_client:{PH}")),
    "cb_enc_no": (_encuesta("1"), _press(f"mb:enc_no:{PH}")),
    "cb_enc_ok": (_encuesta("1"), _press("mb:enc_ok:2026-12-20")),
    "cb_enc_ok_off": (_encuesta("0", first=False), _press("mb:enc_ok:2026-12-20")),
    "cb_enc_ok_old": (_encuesta("1"), _press("mb:enc_ok:2026-11-01")),
    "cb_unknown_action": (_nothing, _press(f"mb:zzz:{PH}")),
    "cb_bad_data": (_nothing, _press("xx")),
}


@pytest.mark.parametrize("name", list(SCENARIOS))
async def test_en_admin_gets_no_cyrillic(monkeypatch, name):
    setup, update = SCENARIOS[name]
    setup(monkeypatch)
    sent = await _run(update(EN_ID), EN_ID)
    assert sent, f"{name}: ничего не отправилось"
    left = [s for _, _, p in sent for s in _strings(p) if textos_en.faltan(s)]
    assert not left, f"{name}: осталось по-русски: {left}"


@pytest.mark.parametrize("name", list(SCENARIOS))
async def test_ru_admin_gets_same_russian_as_before(monkeypatch, name):
    setup, update = SCENARIOS[name]
    setup(monkeypatch)
    now = await _run(update(RU_ID), RU_ID)

    async def no_translation(chat_id, text, markup):
        return text, markup
    monkeypatch.setattr(escalation, "_for_chat", no_translation)   # как было до перевода
    before = await _run(update(RU_ID), RU_ID)
    assert now == before
    texts = [s for _, _, p in now for s in _strings(p)]
    assert not texts or any(textos_en.CIRILICA.search(s) for s in texts), f"{name}: RU получил не русский: {texts}"


# ===== Отдельные проверки =====

async def test_en_bottom_buttons_still_work(monkeypatch):
    """Нижние кнопки у EN-человека подписаны по-английски, и нажатие английской подписи работает."""
    _status(monkeypatch)
    sent = await _run(_msg("/help", EN_ID), EN_ID)
    kb = next(p["reply_markup"] for _, _, p in sent if "keyboard" in (p.get("reply_markup") or {}))
    labels = [b["text"] for row in kb["keyboard"] for b in row]
    assert labels == ["⏸ Stop the bot", "▶️ Turn the bot on", "📊 Status"]
    assert kb["resize_keyboard"] is True and kb["is_persistent"] is True
    sent = await _run(_msg("📊 Status", EN_ID), EN_ID)
    assert sent[0][2]["text"].startswith("📊 Status\nbot_paused = 1 (⏸ paused)")
    # старая русская клавиатура у того же человека тоже работает
    sent = await _run(_msg("📊 Статус", EN_ID), EN_ID)
    assert sent[0][2]["text"].startswith("📊 Status\n")


async def test_edited_buttons_follow_presser_language(monkeypatch):
    """«Общаться лично» на алерте: у EN кнопки на том же сообщении меняются на английские, у RU — русские."""
    _modes(monkeypatch)
    for uid, want in ((EN_ID, "↩️ Give back to the bot"), (RU_ID, "↩️ Вернуть боту")):
        sent = await _run(_cb(f"mb:takeover:{PH}", uid), uid)
        edit = next(p for _, m, p in sent if m == "editMessageReplyMarkup")
        labels = [b["text"] for row in edit["reply_markup"]["inline_keyboard"] for b in row]
        assert want in labels
        toast = next(p for _, m, p in sent if m == "answerCallbackQuery")
        assert toast["text"] == ("Done" if uid == EN_ID else "Готово")


async def test_pause_notice_to_other_admin_in_their_language(monkeypatch):
    """RU нажала «Остановить бота» — EN-админ получает уведомление по-английски, и наоборот."""
    _running(monkeypatch)
    SENT.clear()
    await mb.handle_update(_msg(mb.BTN_STOP, RU_ID))
    to_en = [p["text"] for c, _, p in SENT if c == str(EN_ID)]
    assert to_en == ["⏸ Bot stopped (by: X (tg:999))"]
    SENT.clear()
    await mb.handle_update(_msg("⏸ Stop the bot", EN_ID))
    to_ru = [p["text"] for c, _, p in SENT if c == str(RU_ID)]
    assert to_ru == ["⏸ Бот остановлен (кем: X (tg:777))"]


async def test_examples_en(monkeypatch):
    """Несколько готовых фраз целиком — как их видит Рита."""
    _foto("ok")(monkeypatch)
    sent = await _run(_cb(f"mb:photo_retry:{PH}", EN_ID), EN_ID)
    assert [p.get("text") for _, _, p in sent] == ["Asking for another",
                                                  "🔄 The bot asked 5215512345678 for another photo."]
    _leads(monkeypatch)
    sent = await _run(_msg("/leads", EN_ID), EN_ID)
    assert sent[0][2]["text"] == (
        "📋 Active leads\n\n"
        "• Juan — Good fit ✋ a person replies\n    5215512345678\n"
        "• no name — Knows the price\n    5215500000000\n"
        "• Luis — Call booked\n    5215500000001\n"
        "\n👉 Details: /lead + number")


async def test_group_chat_stays_russian(monkeypatch):
    """Группа (отрицательный chat_id) — как раньше, по-русски."""
    _nothing(monkeypatch)
    SENT.clear()
    await mb.handle_update({"message": {"text": "/crm", "from": {"id": EN_ID}, "chat": {"id": -100123}}})
    assert SENT[0][2]["text"] == "Панель MatchMatch CRM — открой кнопкой ниже 👇"
