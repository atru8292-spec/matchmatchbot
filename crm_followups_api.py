"""CRM: вкладка «Фоллоу апы» — свои фоллоу апы (условие, текст, фото), 2026-12-02. Логика — seguimientos.py.

GET    /api/mini/followups               — свои правила + сколько ушло (всего, за 7 дней) + авто-рассылки вкл/выкл
                                          + системные тексты (что бот шлет сам), их можно править
PUT    /api/mini/followups/system/{key}  — поправить системный текст (пусто = вернуть как было)
POST   /api/mini/followups               — новое правило (по умолчанию выключено)
PATCH  /api/mini/followups/{id}          — правка, вкл/выкл
DELETE /api/mini/followups/{id}          — удалить (кому уже ушло — так и остается)
GET    /api/mini/followups/{id}/count    — скольким людям уйдет прямо сейчас
POST   /api/mini/followups/{id}/test     — пробно себе в бот для лидов (только тестеры)
POST   /api/mini/followups/media         — загрузить фото/видео (ссылка для правила)
"""
from __future__ import annotations

import asyncio
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel

import db
import media
import seguimientos
import textos_auto
import vision
from config import settings
from mini_api import _alert_500, _team_name
from mini_auth import require_admin

logger = logging.getLogger("matchmatch.crm_followups_api")
router = APIRouter(prefix="/api/mini", tags=["crm-followups"])


def _require_db() -> None:
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")


class RuleIn(BaseModel):
    name: Optional[str] = None
    text: Optional[str] = None
    interest: Optional[str] = None
    trigger: Optional[str] = None
    days: Optional[int] = None
    stages: Optional[List[str]] = None
    media: Optional[List[str]] = None
    enabled: Optional[bool] = None


def _out(r: dict, stats: dict) -> dict:
    return {**r, **stats.get(r["id"], {"total": 0, "week": 0})}


@router.get("/followups")
async def list_followups(_: dict = Depends(require_admin)) -> dict:
    _require_db()
    try:
        rules = await seguimientos.get_rules()
        stats = await db.cfu_stats()
        auto = (await db.get_settings(["scheduler_enabled"])).get("scheduler_enabled") == "1"
        system = await textos_auto.listing()
    except Exception as e:
        await _alert_500("followups_list", e)
    return {"rules": [_out(r, stats) for r in rules], "autoOn": auto, "system": system}


class SystemTextIn(BaseModel):
    text: str = ""


@router.put("/followups/system/{key}")
async def save_system_text(key: str, body: SystemTextIn, user: dict = Depends(require_admin)) -> dict:
    """Поправить текст системного фоллоу апа или напоминания (textos_auto). Пусто — вернуть как было."""
    _require_db()
    try:
        res = await textos_auto.save(key, body.text)
        logger.info("auto_text %s поправил(а) %s, исправлен: %s", key, _team_name(user), res["edited"])
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown text")
    except textos_auto.Invalid as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        await _alert_500("followups_system_text", e)
    return res


@router.post("/followups")
async def create_followup(body: RuleIn, user: dict = Depends(require_admin)) -> dict:
    _require_db()
    try:
        return await seguimientos.create(body.model_dump(), _team_name(user))
    except seguimientos.Invalid as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        await _alert_500("followups_create", e)


@router.patch("/followups/{rule_id}")
async def update_followup(rule_id: str, body: RuleIn, user: dict = Depends(require_admin)) -> dict:
    _require_db()
    try:
        r = await seguimientos.update(rule_id, body.model_dump(), _team_name(user))
    except seguimientos.Invalid as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        await _alert_500("followups_update", e)
    if r is None:
        raise HTTPException(status_code=404, detail="Not found")
    return r


@router.delete("/followups/{rule_id}")
async def delete_followup(rule_id: str, _: dict = Depends(require_admin)) -> dict:
    _require_db()
    try:
        ok = await seguimientos.delete(rule_id)
    except Exception as e:
        await _alert_500("followups_delete", e)
    if not ok:
        raise HTTPException(status_code=404, detail="Not found")
    return {"ok": True}


async def _rule(rule_id: str) -> dict:
    r = next((x for x in await seguimientos.get_rules() if x["id"] == rule_id), None)
    if r is None:
        raise HTTPException(status_code=404, detail="Not found")
    return r


@router.get("/followups/{rule_id}/count")
async def count_followup(rule_id: str, _: dict = Depends(require_admin)) -> dict:
    _require_db()
    r = await _rule(rule_id)
    try:
        return {"count": await seguimientos.count_now(r)}
    except Exception as e:
        await _alert_500("followups_count", e)


@router.post("/followups/{rule_id}/test")
async def test_followup(rule_id: str, user: dict = Depends(require_admin)) -> dict:
    """Пробно себе: только тем, кому бот для лидов вообще пишет (тестеры), иначе 409."""
    _require_db()
    r = await _rule(rule_id)
    tg_id = user.get("id")
    if f"tg_{tg_id}" not in settings.tg_lead_tester_keys:
        raise HTTPException(status_code=409, detail="Only testers can receive a test")
    try:
        await seguimientos.send_test(r, int(tg_id), user.get("first_name"))
    except Exception as e:
        await _alert_500("followups_test", e)
    return {"ok": True}


@router.post("/followups/media")
async def upload_followup_media(file: UploadFile = File(...), _: dict = Depends(require_admin)) -> dict:
    """Фото (jpg/png/webp до лимита) или видео (сжимается в mp4) → публичная ссылка для правила."""
    _require_db()
    kind = media.classify(file.content_type or "")
    if not kind:
        raise HTTPException(status_code=422, detail="Unsupported file: image (jpg/png/webp) or video (mp4)")
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=422, detail="Empty file")
    if len(raw) > media.UPLOAD_MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"File too large (max {media.UPLOAD_MAX_BYTES // (1024 * 1024)} MB)")
    if kind == "image":
        if len(raw) > media.IMAGE_MAX_BYTES:
            raise HTTPException(status_code=413, detail=f"Image over {media.IMAGE_MAX_BYTES // (1024 * 1024)} MB")
        data, ext, ctype = raw, media.IMAGE_EXTS[(file.content_type or "").lower()], file.content_type
    else:
        try:
            data = await asyncio.to_thread(media.transcode_video, raw)
        except (media.VideoTooLargeError, media.VideoProcessingError) as e:
            raise HTTPException(status_code=422, detail=str(e))
        ext, ctype = "mp4", "video/mp4"
    try:
        url, _path = await vision.upload_event_media(data, ext, ctype)
    except Exception as e:
        await _alert_500("followups_media", e)
    if not url:
        raise HTTPException(status_code=502, detail="Upload failed")
    return {"url": url, "kind": kind}
