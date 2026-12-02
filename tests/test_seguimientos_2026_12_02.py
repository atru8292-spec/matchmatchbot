"""Свои фоллоу апы из CRM (2026-12-02): условие, текст, фото; рассылка в тик планировщика."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import db
import seguimientos as sg
import sender
import tg_channel
from config import settings

NOON = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)      # 12:00 Мехико
NIGHT = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)      # 23:00 Мехико
RULE = {"id": "r1", "name": "Не купил", "text": "Hola [nombre]! 🤍\n\nTodavía hay lugares", "interest": "event",
        "trigger": "stage", "days": 3, "stages": ["lost"], "media": ["https://x/a.jpg"], "enabled": True}


@pytest.fixture
def store(monkeypatch):
    box = {"v": json.dumps([RULE])}
    monkeypatch.setattr(db, "get_setting", AsyncMock(side_effect=lambda k: box["v"]))
    monkeypatch.setattr(db, "set_setting", AsyncMock(side_effect=lambda k, v: box.__setitem__("v", v)))
    return box


# ── проверка полей ──

def test_clean_ok():
    r = sg.clean({"text": "hola", "days": "2", "trigger": "silence"})
    assert r["days"] == 2 and r["interest"] == "any" and r["enabled"] is False and r["name"] == "hola"


@pytest.mark.parametrize("body,msg", [
    ({"text": "", "days": 2}, "text"),
    ({"text": "x", "days": 0}, "days"),
    ({"text": "x", "days": 2, "interest": "vip"}, "interest"),
    ({"text": "x", "days": 2, "stages": ["nope"]}, "stage"),
    ({"text": "x", "days": 2, "trigger": "stage"}, "stage"),
])
def test_clean_rejects(body, msg):
    with pytest.raises(sg.Invalid, match=msg):
        sg.clean(body)


def test_personalize():
    assert sg.personalize("Hola [nombre]! 🤍\n\nqué tal?", "Juan Pérez") == ["Hola Juan! 🤍", "qué tal?"]
    assert sg.personalize("Hola [nombre]! 🤍", None) == ["Hola! 🤍"]


# ── рассылка ──

@pytest.fixture
def send(monkeypatch, store):
    monkeypatch.setattr(db, "cfu_candidates", AsyncMock(return_value=[
        {"phone": "tg_1", "name": "Juan", "interest": "event", "funnel_stage": "lost"}]))
    monkeypatch.setattr(db, "cfu_mark", AsyncMock())
    monkeypatch.setattr(db, "save_outbound", AsyncMock())
    s = AsyncMock(return_value=2)
    monkeypatch.setattr(sender, "send", s)
    m = AsyncMock(return_value=True)
    monkeypatch.setattr(sender, "_send_content_uri", m)
    return s, m


async def test_run_sends_text_then_photo_and_marks(send):
    s, m = send
    assert await sg.run(NOON) == 1
    s.assert_awaited_once_with("tg_1", ["Hola Juan! 🤍", "Todavía hay lugares"])
    db.cfu_mark.assert_awaited_once_with("tg_1", "r1")
    assert m.await_args.args[1] == "https://x/a.jpg"
    args = db.cfu_candidates.await_args.args
    assert args[:5] == ("r1", "event", ["lost"], "stage", 3)


async def test_run_not_at_night(send):
    assert await sg.run(NIGHT) == 0
    db.cfu_candidates.assert_not_awaited()


async def test_disabled_rule_not_sent(send, store):
    store["v"] = json.dumps([{**RULE, "enabled": False}])
    assert await sg.run(NOON) == 0
    send[0].assert_not_awaited()


async def test_text_failed_marked_not_retried(send):
    # не ушло (лид заблокировал бота и т.п.): отметка стоит, каждый час не пробуем; фото не шлем
    send[0].return_value = 0
    assert await sg.run(NOON) == 0
    db.cfu_mark.assert_awaited_once_with("tg_1", "r1")
    send[1].assert_not_awaited()


async def test_run_excludes_no_followup_stages(send):
    await sg.run(NOON)
    ex = db.cfu_candidates.await_args.kwargs["exclude"]
    assert {"rejected", "lost", "client_agency", "videocall_set"} <= set(ex)


def test_rejected_stage_not_allowed():
    with pytest.raises(sg.Invalid, match="rejected"):
        sg.clean({"text": "x", "days": 2, "trigger": "stage", "stages": ["rejected"]})


def test_only_our_storage_media(monkeypatch):
    monkeypatch.setattr(settings, "supabase_url", "https://abc.supabase.co")
    r = sg.clean({"text": "x", "days": 2, "media": ["https://evil.example/a.jpg",
                                                     "https://abc.supabase.co/storage/v1/object/public/m/a.jpg"]})
    assert r["media"] == ["https://abc.supabase.co/storage/v1/object/public/m/a.jpg"]


async def test_one_per_lead_per_tick(send, store):
    store["v"] = json.dumps([RULE, {**RULE, "id": "r2"}])
    assert await sg.run(NOON) == 1
    assert send[0].await_count == 1


# ── CRM ──

@pytest.fixture
def client(monkeypatch, store):
    from main import app
    from mini_auth import require_admin
    app.dependency_overrides[require_admin] = lambda: {"id": 7421556718, "first_name": "Рита"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "cfu_stats", AsyncMock(return_value={"r1": {"total": 4, "week": 1}}))
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"scheduler_enabled": "1"}))
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_api_list(client):
    d = client.get("/api/mini/followups").json()
    assert d["autoOn"] is True and d["rules"][0]["id"] == "r1" and d["rules"][0]["total"] == 4


def test_api_create_update_delete(client, store):
    r = client.post("/api/mini/followups", json={"text": "Hola [nombre]", "days": 5, "trigger": "silence",
                                                  "interest": "agency"})
    assert r.status_code == 200
    rid = r.json()["id"]
    assert r.json()["enabled"] is False and r.json()["createdBy"] == "Рита"
    assert client.patch(f"/api/mini/followups/{rid}", json={"enabled": True}).json()["enabled"] is True
    assert client.post("/api/mini/followups", json={"text": "", "days": 5}).status_code == 422
    assert client.delete(f"/api/mini/followups/{rid}").status_code == 200
    assert client.delete(f"/api/mini/followups/{rid}").status_code == 404
    assert [x["id"] for x in json.loads(store["v"])] == ["r1"]


def test_api_count(client, monkeypatch):
    monkeypatch.setattr(db, "cfu_candidates", AsyncMock(return_value=7))
    assert client.get("/api/mini/followups/r1/count").json() == {"count": 7}
    assert db.cfu_candidates.await_args.kwargs["count_only"] is True


def test_api_test_send_only_testers(client, monkeypatch):
    monkeypatch.setattr(settings, "tg_lead_testers", "7421556718")
    monkeypatch.setattr(sender, "render_bubbles", AsyncMock(side_effect=lambda b, p: b))
    txt, med = AsyncMock(), AsyncMock()
    monkeypatch.setattr(tg_channel, "send_text", txt)
    monkeypatch.setattr(tg_channel, "send_media", med)
    assert client.post("/api/mini/followups/r1/test").status_code == 200
    assert txt.await_args_list[0].args == ("tg_7421556718", "Hola Рита! 🤍")
    med.assert_awaited_once_with("tg_7421556718", "https://x/a.jpg")
    monkeypatch.setattr(settings, "tg_lead_testers", "1")
    assert client.post("/api/mini/followups/r1/test").status_code == 409
