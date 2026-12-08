"""Удобство CRM для Риты (2026-12-08): разбор созвона и бриф на языке CRM того, кто загрузил / нажал."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

import ai
import calls
import db
import post_call
from main import app
from mini_auth import require_admin
from tests.test_crm_calls_2026_11_26 import GOOD_ANALYSIS, PHONE, _chat_response, _lead

RITA = {"id": 7421556718, "first_name": "Rita", "username": "rita"}


def _lang(monkeypatch, langs: dict[int, str]):
    async def lang_of(tg_id):
        return langs.get(tg_id, "ru")
    monkeypatch.setattr(post_call, "lang_of", lang_of)


class TestLangOfName:
    async def test_known_names(self, monkeypatch):
        _lang(monkeypatch, {7421556718: "en"})
        assert await calls.lang_of_name("Рита") == "en"
        assert await calls.lang_of_name("Аня") == "ru"

    async def test_unknown_or_empty_is_ru(self, monkeypatch):
        _lang(monkeypatch, {7421556718: "en"})
        assert await calls.lang_of_name(None) == "ru"
        assert await calls.lang_of_name("Кто-то") == "ru"


class TestAnalyzeLang:
    async def test_en_prompt(self, monkeypatch):
        post = AsyncMock(return_value=_chat_response(json.dumps(GOOD_ANALYSIS)))
        monkeypatch.setattr(ai, "_openai_post", post)
        await calls.analyze("hola", _lead(), "Рита", calls.Cost(), lang="en")
        system = post.call_args.args[1]["messages"][0]["content"]
        assert "по-английски (in English)" in system and "все тексты — по-русски" not in system

    async def test_ru_prompt_unchanged(self, monkeypatch):
        post = AsyncMock(return_value=_chat_response(json.dumps(GOOD_ANALYSIS)))
        monkeypatch.setattr(ai, "_openai_post", post)
        await calls.analyze("hola", _lead(), "Аня", calls.Cost())
        assert post.call_args.args[1]["messages"][0]["content"] == calls.ANALYSIS_PROMPT


class TestBriefLang:
    async def test_en_prompt(self, monkeypatch):
        post = AsyncMock(return_value=_chat_response("- Who: engineer, 40"))
        monkeypatch.setattr(ai, "_openai_post", post)
        monkeypatch.setattr(db, "add_daily_amount", AsyncMock(return_value=0.1))
        msgs = [{"sender": "lead", "text": "hola"}]
        out = await calls.make_brief(_lead(), msgs, [], [], lang="en")
        system = post.call_args.args[1]["messages"][0]["content"]
        assert "по-английски (in English)" in system and "по-русски" not in system
        assert "price not discussed" in system and out == "- Who: engineer, 40"

    async def test_en_empty_without_model(self, monkeypatch):
        post = AsyncMock()
        monkeypatch.setattr(ai, "_openai_post", post)
        out = await calls.make_brief(_lead(), [], [], [], lang="en")
        assert out.startswith("- No chat") and "—" not in out
        post.assert_not_awaited()


class TestBriefEndpointLang:
    @pytest.fixture
    def client(self, monkeypatch):
        app.dependency_overrides[require_admin] = lambda: RITA
        monkeypatch.setattr(db, "is_ready", lambda: True)
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "get_lead_notes", AsyncMock(return_value=[]))
        monkeypatch.setattr(db, "list_lead_calls", AsyncMock(return_value=[]))
        yield TestClient(app)
        app.dependency_overrides.clear()

    def test_rita_en(self, client, monkeypatch):
        _lang(monkeypatch, {7421556718: "en"})
        brief = AsyncMock(return_value="- Who: Luis")
        monkeypatch.setattr(calls, "make_brief", brief)
        r = client.post(f"/api/mini/lead/{PHONE}/brief")
        assert r.status_code == 200 and brief.await_args.kwargs == {"lang": "en"}

    def test_ru_default(self, client, monkeypatch):
        _lang(monkeypatch, {})
        brief = AsyncMock(return_value="- Кто: Luis")
        monkeypatch.setattr(calls, "make_brief", brief)
        client.post(f"/api/mini/lead/{PHONE}/brief")
        assert brief.await_args.kwargs == {"lang": "ru"}



class TestTaskDefaultAssignee:
    """Задача без «кому»: тому, кто ставит, если он ведет лидов; явный null остается без исполнителя."""

    def _client(self, monkeypatch, user):
        from tests.test_crm_calls_2026_11_26 import _task_row
        app.dependency_overrides[require_admin] = lambda: user
        monkeypatch.setattr(db, "is_ready", lambda: True)
        monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=_lead()))
        create = AsyncMock(return_value=_task_row(id=7))
        monkeypatch.setattr(db, "create_lead_task", create)
        return TestClient(app), create

    def teardown_method(self):
        app.dependency_overrides.clear()

    def test_missing_goes_to_creator(self, monkeypatch):
        client, create = self._client(monkeypatch, RITA)
        assert client.post(f"/api/mini/lead/{PHONE}/tasks", json={"title": "x"}).status_code == 200
        assert create.await_args.kwargs["assignee"] == "Рита"

    def test_explicit_null_stays_empty(self, monkeypatch):
        client, create = self._client(monkeypatch, RITA)
        client.post(f"/api/mini/lead/{PHONE}/tasks", json={"title": "x", "assignee": None})
        assert create.await_args.kwargs["assignee"] is None

    def test_arina_not_assigned(self, monkeypatch):
        client, create = self._client(monkeypatch, {"id": 1009982311, "first_name": "Arina"})
        client.post(f"/api/mini/lead/{PHONE}/tasks", json={"title": "x"})
        assert create.await_args.kwargs["assignee"] is None


# ── чат вернули боту: фото на проверке и старые сообщения (2026-12-08) ──

from datetime import datetime, timedelta, timezone  # noqa: E402

import main  # noqa: E402

TG = "tg_7421556718"


@pytest.fixture
def back(monkeypatch):
    now = datetime.now(timezone.utc)
    lead = {"phone": TG, "mode": "auto", "extra_data": {}}
    hist = [{"id": 1, "direction": "outbound", "text": "mándame una foto", "created_at": now},
            {"id": 2, "direction": "inbound", "text": "[фото]", "created_at": now}]
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value=lead))
    monkeypatch.setattr(db, "get_conversation_history", AsyncMock(return_value=hist))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"stale_inbound_hours": "12"}))
    reopen = AsyncMock(side_effect=lambda phone, ids: len(ids))
    monkeypatch.setattr(db, "reopen_inbound", reopen)
    deb = AsyncMock()
    monkeypatch.setattr(main, "debouncer", type("D", (), {"trigger": deb})())
    return lead, hist, reopen, deb, now


async def test_pending_photo_not_checked_again(back, monkeypatch):
    lead, hist, reopen, deb, _ = back
    import actions
    monkeypatch.setattr(actions, "foto_pendiente", lambda l: True)
    assert await main.que_espera(TG) == "foto"
    assert await main.continuar_tras_humano(TG) == 0
    reopen.assert_not_awaited()
    deb.assert_not_awaited()


async def test_older_than_12h_not_answered(back):
    lead, hist, reopen, deb, now = back
    hist[1]["created_at"] = now - timedelta(hours=13)
    assert await main.que_espera(TG) == "viejo"
    assert await main.continuar_tras_humano(TG) == 0
    reopen.assert_not_awaited()


async def test_only_fresh_part_reopened(back):
    lead, hist, reopen, deb, now = back
    hist[1]["created_at"] = now - timedelta(hours=20)
    hist.append({"id": 3, "direction": "inbound", "text": "hola??", "created_at": now})
    assert await main.que_espera(TG) == "responde"
    assert await main.continuar_tras_humano(TG) == 1
    assert reopen.await_args.args[1] == [3]
    deb.assert_awaited_once()


async def test_fresh_answered(back):
    lead, hist, reopen, deb, _ = back
    assert await main.que_espera(TG) == "responde"
    assert await main.continuar_tras_humano(TG) == 1


async def test_que_espera_never_raises(monkeypatch):
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(side_effect=RuntimeError("db down")))
    assert await main.que_espera(TG) == "nada"


def test_release_endpoint_reports_waiting(monkeypatch):
    app.dependency_overrides[require_admin] = lambda: RITA
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "set_auto", AsyncMock(return_value=True))
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    monkeypatch.setattr(main, "que_espera", AsyncMock(return_value="viejo"))
    cont = MagicMock()
    monkeypatch.setattr(main, "continuar_en_fondo", cont)
    try:
        r = TestClient(app).post(f"/api/mini/lead/{TG}/release")
        assert r.status_code == 200 and r.json()["waiting"] == "viejo" and r.json()["mode"] == "auto"
        cont.assert_called_once()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("estado,lang,piece", [("viejo", "en", "over 12 hours"), ("foto", "ru", "Фото лида"),
                                                ("responde", "ru", None)])
async def test_telegram_release_hint(monkeypatch, estado, lang, piece):
    import manager_bot
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": TG, "mode": "manual"}))
    monkeypatch.setattr(db, "resume_lead", AsyncMock(return_value=True))
    monkeypatch.setattr(manager_bot, "_answer_callback", AsyncMock())
    monkeypatch.setattr(manager_bot, "_edit_reply_markup", AsyncMock())
    reply = AsyncMock()
    monkeypatch.setattr(manager_bot, "_reply", reply)
    monkeypatch.setattr(main, "que_espera", AsyncMock(return_value=estado))
    monkeypatch.setattr(main, "continuar_en_fondo", MagicMock())
    _lang(monkeypatch, {7421556718: lang})
    await manager_bot._cb_release(7421556718, "cb", TG)
    texts = [c.args[1] for c in reply.await_args_list]
    if piece:
        assert any(piece in x for x in texts)
    else:
        assert len(texts) == 1                       # только «Бот снова отвечает»
