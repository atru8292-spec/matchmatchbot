"""Удобство CRM для Риты (2026-12-08): разбор созвона и бриф на языке CRM того, кто загрузил / нажал."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock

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
