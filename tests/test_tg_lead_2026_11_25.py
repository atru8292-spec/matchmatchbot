"""Бот для лидов в Telegram (2026-11-25): ключ tg_<id>, разбор Update, отправка по каналу,
«печатает», остановка отправки при перехвате чата, вебхук с секретом и пропуском только тестеров."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import db
import escalation
import main
import phones
import sender
import tg_channel
import vision
from config import settings


def _upd(**msg):
    base = {"message_id": 5, "date": 1764000000,
            "chat": {"id": 777, "type": "private"},
            "from": {"id": 777, "is_bot": False, "first_name": "Juan", "last_name": "Pérez",
                     "username": "juanp"}}
    base.update(msg)
    return {"update_id": 1, "message": base}


# ===== ключ лида =====

class TestPhones:
    def test_tg_key_kept_by_canonical(self):
        # без этого tg_7… стал бы wa_7… и попал под фильтр российских номеров
        assert phones.canonical_phone("tg_7123456") == "tg_7123456"
        assert phones.phone_variants("tg_7123456") == ["tg_7123456"]

    def test_wa_unchanged(self):
        assert phones.canonical_phone("wa_525512345678") == "wa_5215512345678"

    def test_db_wa_phone_keeps_tg(self):
        assert db._wa_phone("tg_42") == "tg_42"
        assert db._wa_phone("+52 55 1234 5678") == "wa_525512345678"

    def test_not_tg(self):
        assert not phones.is_tg("tg_abc")
        assert not phones.is_tg("wa_123")
        assert not phones.is_tg(None)

    def test_testers_in_bypass(self, monkeypatch):
        monkeypatch.setattr(settings, "tg_lead_testers", "111, 222,abc,")
        assert settings.tg_lead_tester_keys == {"tg_111", "tg_222"}
        assert "tg_111" in settings.silent_bypass_set


# ===== разбор Update =====

class TestNormalize:
    def test_text(self):
        nm = tg_channel.normalize_update(_upd(text="  hola, busco pareja "))
        assert nm.phone == "tg_777" and nm.channel == "telegram"
        assert nm.content_type == "text" and nm.user_text == "hola, busco pareja"
        assert nm.user_name == "Juan Pérez (@juanp)"
        assert nm.external_message_id == "tg_777_5"
        assert nm.received_at.startswith("2025-")

    def test_start_is_greeting_with_param(self):
        nm = tg_channel.normalize_update(_upd(text="/start ig_reel"))
        assert nm.user_text == "Hola"
        assert nm.media_info == {"start_param": "ig_reel", "is_start": True}

    def test_plain_start(self):
        nm = tg_channel.normalize_update(_upd(text="/start"))
        assert nm.user_text == "Hola" and nm.media_info == {"is_start": True}

    def test_other_command_dropped(self):
        assert tg_channel.normalize_update(_upd(text="/help")) is None

    def test_photo_largest_with_caption(self):
        nm = tg_channel.normalize_update(_upd(
            photo=[{"file_id": "small"}, {"file_id": "big"}], caption=" Juan, 40 "))
        assert nm.content_type == "photo"
        assert nm.media_info["content_uri"] == "tgfile:big"
        assert nm.caption == "Juan, 40"
        assert nm.user_text == "[photo received]"

    def test_voice(self):
        nm = tg_channel.normalize_update(_upd(voice={"file_id": "v1"}))
        assert nm.content_type == "voice" and nm.media_info["content_uri"] == "tgfile:v1"

    def test_image_document_is_photo(self):
        nm = tg_channel.normalize_update(_upd(document={"file_id": "d", "mime_type": "image/png"}))
        assert nm.content_type == "photo"

    def test_pdf_is_document(self):
        nm = tg_channel.normalize_update(_upd(document={"file_id": "d", "mime_type": "application/pdf"}))
        assert nm.content_type == "document"

    @pytest.mark.parametrize("upd", [
        {"update_id": 1, "edited_message": {"text": "x"}},
        _upd(text="hola", chat={"id": -100, "type": "group"}),
        _upd(text="hola", **{"from": {"id": 777, "is_bot": True}}),
        _upd(sticker={"file_id": "s"}),
        {"update_id": 1},
    ])
    def test_dropped(self, upd):
        assert tg_channel.normalize_update(upd) is None


# ===== форматирование =====

class TestHtml:
    def test_strike_bold_escape(self):
        out = tg_channel.to_html("~9000 MXN~ *$6,000* <b>&")
        assert out == "<s>9000 MXN</s> <b>$6,000</b> &lt;b&gt;&amp;"

    def test_no_false_markup(self):
        assert tg_channel.to_html("5 * 3 * 2") == "5 * 3 * 2"
        url = "https://x.com/a_b_c/d_e"
        assert tg_channel.to_html(url) == url

    def test_media_kind(self):
        assert tg_channel.media_kind("https://s/x.MP4?t=1") == "video"
        assert tg_channel.media_kind("https://s/x.jpg") == "photo"


# ===== отправка =====

class TestSend:
    async def test_send_one_tg_routes_to_telegram(self, monkeypatch):
        st = AsyncMock()
        monkeypatch.setattr(tg_channel, "send_text", st)
        post = AsyncMock()
        monkeypatch.setattr(sender.httpx, "AsyncClient", post)  # Wazzup не трогаем
        assert await sender.send_one("tg_777", "hola") is True
        st.assert_awaited_once_with("tg_777", "hola", None)
        post.assert_not_called()

    async def test_send_one_tg_failure_alerts(self, monkeypatch):
        monkeypatch.setattr(tg_channel, "send_text", AsyncMock(side_effect=RuntimeError("403 blocked")))
        alert = AsyncMock()
        monkeypatch.setattr(escalation, "notify_error", alert)
        assert await sender.send_one("tg_777", "hola") is False
        assert alert.await_args.args[2] == "tg_777"

    async def test_send_keeps_tg_prefix_and_types(self, monkeypatch):
        one = AsyncMock(return_value=True)
        typing = AsyncMock()
        monkeypatch.setattr(sender, "send_one", one)
        monkeypatch.setattr(tg_channel, "send_typing", typing)
        monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        monkeypatch.setattr(sender.random, "uniform", lambda a, b: 3.0)
        n = await sender.send("tg_777", ["Hola guapo", "¿Cómo estás?"])
        assert n == 2
        assert [c.args[0] for c in one.await_args_list] == ["tg_777", "tg_777"]
        # «печатает» перед каждым пузырём (пауза в Telegram короче с 2026-11-29 — одно обновление на пузырь)
        assert typing.await_count >= 2

    async def test_wa_no_typing(self, monkeypatch):
        monkeypatch.setattr(sender, "send_one", AsyncMock(return_value=True))
        typing = AsyncMock()
        monkeypatch.setattr(tg_channel, "send_typing", typing)
        monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        await sender.send("wa_5215512345678", ["hola"])
        typing.assert_not_awaited()

    async def test_takeover_mid_send_stops(self, monkeypatch):
        """Аня нажала «Общаюсь лично» после первого пузыря — второй не уходит."""
        async def one_then_takeover(chat_id, text):
            sender.note_human_takeover("tg_779")
            return True
        one = AsyncMock(side_effect=one_then_takeover)
        monkeypatch.setattr(sender, "send_one", one)
        monkeypatch.setattr(tg_channel, "send_typing", AsyncMock())
        monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        assert await sender.send("tg_779", ["uno", "dos"]) == 1
        assert one.await_count == 1

    async def test_takeover_during_ai_stops_whole_reply(self, monkeypatch):
        """Чат забрали, пока модель думала (после начала обработки) — ни текст, ни медиа не уходят."""
        one = AsyncMock(return_value=True)
        sm = AsyncMock()
        monkeypatch.setattr(sender, "send_one", one)
        monkeypatch.setattr(tg_channel, "send_media", sm)
        monkeypatch.setattr(tg_channel, "send_typing", AsyncMock())
        monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
        monkeypatch.setattr(db, "save_outbound", AsyncMock())

        async def burst():
            sender.set_interrupt_check(None)
            sender.note_human_takeover("tg_778")
            n = await sender.send("tg_778", ["uno"])
            ok = await sender.send_media("tg_778", "https://s/ev.mp4", "video")
            return n, ok
        import asyncio
        assert await asyncio.create_task(burst()) == (0, False)
        one.assert_not_awaited()
        sm.assert_not_awaited()

    async def test_old_takeover_does_not_block_later_send(self, monkeypatch):
        """Прощание после «Бот больше не пишет» (отправка начата после отметки) — уходит."""
        one = AsyncMock(return_value=True)
        monkeypatch.setattr(sender, "send_one", one)
        monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        sender.note_human_takeover("wa_5215500000001")
        real = sender.time.monotonic
        monkeypatch.setattr(sender.time, "monotonic", lambda: real() + 1)
        assert await sender.send("wa_5215500000001", ["adiós"]) == 1

    async def test_unreachable_lead_stops_followups(self, monkeypatch):
        monkeypatch.setattr(tg_channel, "send_text", AsyncMock(side_effect=RuntimeError(
            "Telegram sendMessage: 403 Forbidden: bot was blocked by the user")))
        monkeypatch.setattr(escalation, "notify_error", AsyncMock())
        upd = AsyncMock()
        monkeypatch.setattr(db, "update_lead_fields", upd)
        assert await sender.send_one("tg_777", "hola") is False
        upd.assert_awaited_once_with("tg_777", next_followup_at=None)

    async def test_other_error_keeps_followups(self, monkeypatch):
        monkeypatch.setattr(tg_channel, "send_text", AsyncMock(side_effect=RuntimeError(
            "Telegram sendMessage: 429 Too Many Requests")))
        monkeypatch.setattr(escalation, "notify_error", AsyncMock())
        upd = AsyncMock()
        monkeypatch.setattr(db, "update_lead_fields", upd)
        assert await sender.send_one("tg_777", "hola") is False
        upd.assert_not_awaited()

    async def test_media_tg(self, monkeypatch):
        sm = AsyncMock()
        monkeypatch.setattr(tg_channel, "send_media", sm)
        monkeypatch.setattr(tg_channel, "send_typing", AsyncMock())
        monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
        monkeypatch.setattr(db, "save_outbound", AsyncMock())
        assert await sender.send_media("tg_777", "https://s/ev.mp4", "video") is True
        sm.assert_awaited_once_with("tg_777", "https://s/ev.mp4")

    async def test_media_tg_failure(self, monkeypatch):
        monkeypatch.setattr(tg_channel, "send_media", AsyncMock(side_effect=RuntimeError("x")))
        monkeypatch.setattr(tg_channel, "send_typing", AsyncMock())
        monkeypatch.setattr(sender.asyncio, "sleep", AsyncMock())
        monkeypatch.setattr(escalation, "notify_error", AsyncMock())
        save = AsyncMock()
        monkeypatch.setattr(db, "save_outbound", save)
        assert await sender.send_media("tg_777", "https://s/ev.jpg") is False
        save.assert_not_awaited()


# ===== медиа лида =====

async def test_download_media_tgfile(monkeypatch):
    dl = AsyncMock(return_value=b"img")
    monkeypatch.setattr(tg_channel, "download_file", dl)
    assert await vision.download_media("tgfile:abc") == b"img"
    dl.assert_awaited_once_with("abc")


async def test_call_error_hides_token(monkeypatch):
    """Сетевая ошибка не должна унести URL с токеном в лог/алерт."""
    import httpx
    monkeypatch.setattr(settings, "tg_lead_bot_token", "123:SECRET")

    class Boom:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, **k):
            raise httpx.ConnectError(f"fail {url}")
    monkeypatch.setattr(tg_channel.httpx, "AsyncClient", Boom)
    with pytest.raises(RuntimeError) as ei:
        await tg_channel._call("getMe", {})
    assert "SECRET" not in str(ei.value)


# ===== алерты =====

def test_alert_link_for_tg():
    assert "wa.me" not in escalation._wa_link("tg_777")
    kb = escalation.card_action_kb("tg_777", is_manual=False)
    assert all("url" not in b for row in kb["inline_keyboard"] for b in row)
    kb_wa = escalation.card_action_kb("wa_5215512345678", is_manual=False)
    assert kb_wa["inline_keyboard"][0][0]["url"].startswith("https://wa.me/")


# ===== вебхук =====

@pytest.fixture()
def hook(monkeypatch):
    monkeypatch.setattr(settings, "tg_lead_bot_token", "123:abc")
    monkeypatch.setattr(settings, "tg_lead_webhook_secret", "s3cr3t-s3cr3t-s3cr3t")
    monkeypatch.setattr(settings, "tg_lead_testers", "777")
    monkeypatch.setattr(settings, "tg_lead_open", False)
    ingest = AsyncMock()
    monkeypatch.setattr(main, "_ingest", ingest)
    closed = AsyncMock()
    monkeypatch.setattr(escalation, "notify_tg_closed", closed)
    main._tg_closed_alerted.clear()
    main._tg_closed_window.clear()
    client = TestClient(main.app)
    return SimpleNamespace(client=client, ingest=ingest, closed=closed)


def _post(h, upd, path="s3cr3t-s3cr3t-s3cr3t", header="s3cr3t-s3cr3t-s3cr3t"):
    return h.client.post(f"/webhook/tglead/{path}", json=upd,
                         headers={"X-Telegram-Bot-Api-Secret-Token": header})


def test_webhook_tester_ingested(hook):
    r = _post(hook, _upd(text="hola"))
    assert r.status_code == 200
    nm = hook.ingest.await_args.args[0]
    assert nm.phone == "tg_777" and nm.user_text == "hola"


@pytest.mark.parametrize("path,header", [("wrong", "s3cr3t-s3cr3t-s3cr3t"),
                                         ("s3cr3t-s3cr3t-s3cr3t", "wrong"),
                                         ("s3cr3t-s3cr3t-s3cr3t", "")])
def test_webhook_bad_secret(hook, path, header):
    assert _post(hook, _upd(text="hola"), path, header).status_code == 403
    hook.ingest.assert_not_awaited()


def test_webhook_empty_config_forbidden(hook, monkeypatch):
    monkeypatch.setattr(settings, "tg_lead_webhook_secret", "")
    assert _post(hook, _upd(text="hola"), "x", "").status_code == 403


def test_webhook_stranger_silent_one_alert(hook):
    stranger = _upd(text="hola", **{"from": {"id": 999, "is_bot": False, "first_name": "X"}},
                    chat={"id": 999, "type": "private"})
    assert _post(hook, stranger).status_code == 200
    assert _post(hook, stranger).status_code == 200
    hook.ingest.assert_not_awaited()
    hook.closed.assert_awaited_once()


def test_webhook_closed_alerts_rate_limited(hook):
    for uid in range(1000, 1000 + main.TG_CLOSED_ALERTS_PER_HOUR + 3):
        _post(hook, _upd(text="hola", **{"from": {"id": uid, "is_bot": False}},
                         chat={"id": uid, "type": "private"}))
    assert hook.closed.await_count == main.TG_CLOSED_ALERTS_PER_HOUR
    hook.ingest.assert_not_awaited()


def test_webhook_non_ascii_secret_403(hook):
    r = hook.client.post("/webhook/tglead/%D1%84", json=_upd(text="hola"),
                         headers={"X-Telegram-Bot-Api-Secret-Token": "x"})
    assert r.status_code == 403


def test_webhook_processing_error_alerts(hook, monkeypatch):
    hook.ingest.side_effect = RuntimeError("db down")
    err = AsyncMock()
    monkeypatch.setattr(escalation, "notify_error", err)
    assert _post(hook, _upd(text="hola")).status_code == 200
    assert err.await_args.args[2] == "tg_777"


def test_webhook_open_for_all(hook, monkeypatch):
    monkeypatch.setattr(settings, "tg_lead_open", True)
    stranger = _upd(text="hola", **{"from": {"id": 999, "is_bot": False}},
                    chat={"id": 999, "type": "private"})
    _post(hook, stranger)
    assert hook.ingest.await_args.args[0].phone == "tg_999"


def test_webhook_group_ignored(hook):
    _post(hook, _upd(text="hola", chat={"id": -5, "type": "group"}))
    hook.ingest.assert_not_awaited()
    hook.closed.assert_not_awaited()


def test_webhook_bad_json_200(hook):
    r = hook.client.post("/webhook/tglead/s3cr3t-s3cr3t-s3cr3t", content=b"nope",
                         headers={"X-Telegram-Bot-Api-Secret-Token": "s3cr3t-s3cr3t-s3cr3t"})
    assert r.status_code == 200


# ===== приём: meta =====

async def test_ingest_stores_channel_and_start(monkeypatch):
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "resolve_lead_phone", AsyncMock(side_effect=lambda p: p))
    up = AsyncMock()
    monkeypatch.setattr(db, "upsert_lead", up)
    monkeypatch.setattr(db, "touch_last_inbound", AsyncMock())
    ins = AsyncMock(return_value=True)
    monkeypatch.setattr(db, "insert_message", ins)
    monkeypatch.setattr(main, "_live_since_safe", AsyncMock(return_value=None))
    trig = AsyncMock()
    monkeypatch.setattr(main, "debouncer", SimpleNamespace(trigger=trig))
    monkeypatch.setattr(main, "_debounce_window", AsyncMock(return_value=(1.0, 2.0)))
    nm = tg_channel.normalize_update(_upd(text="/start ig"))
    await main._ingest(nm)
    assert up.await_args.args[0] == "tg_777"
    meta = ins.await_args.kwargs["meta"]
    assert meta["channel"] == "telegram" and meta["start_param"] == "ig"
    trig.assert_awaited_once()
