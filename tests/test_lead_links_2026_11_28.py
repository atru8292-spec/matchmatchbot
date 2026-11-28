"""Откуда пришел лид (владелица 2026-11-28): ссылка t.me/<бот>?start=<метка> → источник лида (первый «Старт»);
раздел «Ссылки» в CRM: куда какую ставить и кому давать, сколько лидов пришло."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import db
import lead_links
from mini_auth import require_admin


@pytest.mark.parametrize("raw,code", [("instagram", "instagram"), ("ADS_dic", "ads_dic"), ("ref-juan", "ref-juan"),
                                      ("  site ", "site"), ("", None), ("!!!", None), (None, None)])
def test_norm_code(raw, code):
    assert lead_links.norm_code(raw) == code


def test_code_from_label_translit_and_unique():
    assert lead_links.code_from_label("Реклама декабрь", set()) == "reklama_dekabr"
    assert lead_links.code_from_label("Реклама декабрь", {"reklama_dekabr"}) == "reklama_dekabr_2"
    assert lead_links.code_from_label("Café Polanco", set()) == "cafe_polanco"
    assert lead_links.code_from_label("???", set()) == "link"


def test_defaults_instagram_is_anyas_blog():
    ig = next(x for x in lead_links.DEFAULTS if x["code"] == "instagram")
    assert "Ани" in ig["label"]
    assert lead_links.url("ads") == "https://t.me/thematchmatchagencybot?start=ads"


@pytest.mark.asyncio
async def test_record_start_first_touch_only(monkeypatch):
    st = AsyncMock(return_value=True)
    monkeypatch.setattr(db, "set_source_campaign_if_empty", st)
    assert await lead_links.record_start("tg_1", "Instagram")
    st.assert_awaited_once_with("tg_1", "instagram")
    st.reset_mock()
    assert not await lead_links.record_start("tg_1", "%%%")
    st.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_links_defaults_and_broken_json(monkeypatch):
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={}))
    assert [x["code"] for x in await lead_links.get_links()] == ["instagram", "site", "ads", "ref"]
    monkeypatch.setattr(db, "get_settings", AsyncMock(return_value={"lead_links": "{bad"}))
    assert len(await lead_links.get_links()) == 4


# ── API ──

@pytest.fixture
def client(monkeypatch):
    import main
    main.app.dependency_overrides[require_admin] = lambda: {"id": 1009982311, "first_name": "Arina"}
    monkeypatch.setattr(db, "is_ready", lambda: True)
    store = {"lead_links": None}

    async def gs(keys):
        return {k: store[k] for k in keys if store.get(k)}

    async def ss(k, v):
        store[k] = v
    monkeypatch.setattr(db, "get_settings", gs)
    monkeypatch.setattr(db, "set_setting", ss)
    monkeypatch.setattr(db, "source_counts", AsyncMock(return_value={
        "instagram": {"leads": 12, "leads30": 5, "calls": 3, "won": 1},
        "promo_viejo": {"leads": 2, "leads30": 0, "calls": 0, "won": 0}}))
    yield TestClient(main.app), store
    main.app.dependency_overrides.clear()


def test_list_links_with_counts_and_other(client):
    c, _ = client
    r = c.get("/api/mini/links")
    assert r.status_code == 200
    d = r.json()
    ig = next(x for x in d["links"] if x["code"] == "instagram")
    assert ig["url"].endswith("?start=instagram") and ig["leads"] == 12 and ig["won"] == 1 and ig["where"]
    assert [x["code"] for x in d["other"]] == ["promo_viejo"]       # метка без ссылки — цифры не теряются


def test_add_edit_delete_link(client):
    c, store = client
    r = c.post("/api/mini/links", json={"label": "Реклама декабрь", "where": "Facebook", "who": "таргетологу"})
    assert r.status_code == 200 and r.json()["created"] == "reklama_dekabr"
    assert any(x["code"] == "reklama_dekabr" for x in json.loads(store["lead_links"]))
    r = c.patch("/api/mini/links/reklama_dekabr", json={"where": "Instagram Ads"})
    assert next(x for x in r.json()["links"] if x["code"] == "reklama_dekabr")["where"] == "Instagram Ads"
    assert c.patch("/api/mini/links/nope", json={"where": "x"}).status_code == 404
    assert c.post("/api/mini/links", json={"label": "  "}).status_code == 422
    r = c.delete("/api/mini/links/reklama_dekabr")
    assert r.status_code == 200 and all(x["code"] != "reklama_dekabr" for x in r.json()["links"])


def test_lead_source_editable_in_card(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "tg_1"}))
    up = AsyncMock(); monkeypatch.setattr(db, "update_lead_fields", up)
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    assert c.put("/api/mini/lead/tg_1/fields", json={"source": "ref"}).status_code == 200
    assert up.call_args.kwargs == {"source_campaign": "ref"}
    assert c.put("/api/mini/lead/tg_1/fields", json={"source": ""}).status_code == 200
    assert up.call_args.kwargs == {"source_campaign": None}
    assert c.put("/api/mini/lead/tg_1/fields", json={"source": "!!"}).status_code == 422


@pytest.mark.asyncio
async def test_ingest_start_records_source(monkeypatch):
    """«Старт» по ссылке t.me/бот?start=instagram — бот записывает лиду источник."""
    from types import SimpleNamespace

    import main
    import tg_channel
    from tests.test_tg_lead_2026_11_25 import _upd
    monkeypatch.setattr(db, "is_ready", lambda: True)
    monkeypatch.setattr(db, "resolve_lead_phone", AsyncMock(side_effect=lambda p: p))
    monkeypatch.setattr(db, "upsert_lead", AsyncMock())
    monkeypatch.setattr(db, "touch_last_inbound", AsyncMock())
    monkeypatch.setattr(db, "insert_message", AsyncMock(return_value=True))
    monkeypatch.setattr(main, "_live_since_safe", AsyncMock(return_value=None))
    monkeypatch.setattr(main, "debouncer", SimpleNamespace(trigger=AsyncMock()))
    monkeypatch.setattr(main, "_debounce_window", AsyncMock(return_value=(1.0, 2.0)))
    st = AsyncMock(return_value=True); monkeypatch.setattr(db, "set_source_campaign_if_empty", st)
    await main._ingest(tg_channel.normalize_update(_upd(text="/start instagram")))
    st.assert_awaited_once_with("tg_777", "instagram")


def test_card_source_rejects_mangled_tag(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(db, "get_lead_by_phone", AsyncMock(return_value={"phone": "tg_1"}))
    monkeypatch.setattr(db, "update_lead_fields", AsyncMock())
    monkeypatch.setattr(db, "log_manager_action", AsyncMock())
    assert c.put("/api/mini/lead/tg_1/fields", json={"source": "Instagram Ани"}).status_code == 422
    assert c.put("/api/mini/lead/tg_1/fields", json={"source": "Instagram"}).status_code == 200


def test_pipeline_keeps_future_call(monkeypatch):
    """Перенесли или не пришел (сделка open, звонок впереди) — лид остается в «Созвон назначен»."""
    import asyncio
    seen = {}

    class P:
        async def fetch(self, q, *a):
            seen["q"] = q
            return []

        async def fetchval(self, q, *a):
            return 0
    monkeypatch.setattr(db, "_get_pool", lambda: P())
    asyncio.run(db.pipeline_leads(["videocall_set"], without_open_deal=True))
    assert "l.videocall_at > now() OR NOT EXISTS" in seen["q"]
