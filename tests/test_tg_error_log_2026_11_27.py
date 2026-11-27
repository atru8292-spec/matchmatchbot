"""Ошибка Telegram API: в логе причина из ответа Telegram, но не токен бота (2026-11-27)."""
import asyncio
import logging

import httpx

import escalation


class _FakeClient:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None):
        req = httpx.Request("POST", url)
        return httpx.Response(400, request=req,
                              json={"ok": False, "error_code": 400, "description": "Bad Request: chat not found"})


def test_logs_description_without_token(monkeypatch, caplog):
    monkeypatch.setattr(escalation.httpx, "AsyncClient", _FakeClient)
    with caplog.at_level(logging.ERROR, logger="matchmatch.escalation"):
        ok = asyncio.run(escalation._send_telegram("123:SECRET_TOKEN", "42", "hola"))
    assert ok is False
    text = caplog.text
    assert "chat not found" in text and "400" in text
    assert "SECRET_TOKEN" not in text


def test_non_json_error_body_still_logged(monkeypatch, caplog):
    class _Html(_FakeClient):
        async def post(self, url, json=None):
            return httpx.Response(502, request=httpx.Request("POST", url), text="<html>bad gateway</html>")
    monkeypatch.setattr(escalation.httpx, "AsyncClient", _Html)
    with caplog.at_level(logging.ERROR, logger="matchmatch.escalation"):
        assert asyncio.run(escalation._send_telegram("123:SECRET_TOKEN", "42", "hola")) is False
    assert "502" in caplog.text and "SECRET_TOKEN" not in caplog.text


def test_send_dev_only_to_dev_chat(monkeypatch):
    """send_dev — только в чат разработки (Ане — нет), с кнопками; без чата разработки — False."""
    sent = []

    async def fake(token, chat_id, text, reply_markup=None):
        sent.append((chat_id, text, reply_markup))
        return True
    monkeypatch.setattr(escalation, "_send_telegram", fake)
    monkeypatch.setattr(escalation.settings, "tg_alerts_chat_id", "111")
    monkeypatch.setattr(escalation.settings, "tg_manager_chat_id", "999")
    assert asyncio.run(escalation.send_dev("hola", {"inline_keyboard": []})) is True
    assert sent == [("111", "hola", {"inline_keyboard": []})]
    monkeypatch.setattr(escalation.settings, "tg_alerts_chat_id", "")
    assert asyncio.run(escalation.send_dev("hola")) is False and len(sent) == 1
