"""CRM: ссылки на бота с меткой источника (владелица 2026-11-28: «где-то в CRM ссылки, куда какую и кому давать»).

GET    /api/mini/links          — ссылки: название, адрес, куда ставить, кому давать, сколько лидов, звонков, покупок
POST   /api/mini/links          — новая ссылка (метка собирается из названия)
PATCH  /api/mini/links/{code}   — поправить название, «куда», «кому»
DELETE /api/mini/links/{code}   — убрать из списка (у лидов источник остается)
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import db
import lead_links
from mini_api import _alert_500
from mini_auth import require_admin

logger = logging.getLogger("matchmatch.crm_links_api")
router = APIRouter(prefix="/api/mini", tags=["crm-links"])

_ZERO = {"leads": 0, "leads30": 0, "calls": 0, "won": 0}
_LOCK = asyncio.Lock()   # правка справочника — чтение и запись целиком: две правки разом не теряются


def _require_db() -> None:
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Database not connected")


def _out(item: dict, counts: dict) -> dict:
    return {**item, "url": lead_links.url(item["code"]), **counts.get(item["code"], _ZERO)}


async def _payload() -> dict:
    links = await lead_links.get_links()
    counts = await db.source_counts()
    known = {x["code"] for x in links}
    # метки, которых нет в списке (ссылку удалили или завели не через CRM) — чтобы цифры не терялись
    other = [{"code": c, "url": lead_links.url(c), **n} for c, n in sorted(counts.items())
             if c not in known and lead_links.norm_code(c) == c]
    return {"links": [_out(x, counts) for x in links], "other": other}


@router.get("/links")
async def list_links(_: dict = Depends(require_admin)) -> dict:
    _require_db()
    try:
        return await _payload()
    except Exception as e:
        await _alert_500("links_list", e)


class LinkIn(BaseModel):
    label: str
    where: Optional[str] = None
    who: Optional[str] = None


class LinkPatch(BaseModel):
    label: Optional[str] = None
    where: Optional[str] = None
    who: Optional[str] = None


@router.post("/links")
async def add_link(body: LinkIn, _: dict = Depends(require_admin)) -> dict:
    _require_db()
    label = (body.label or "").strip()
    if not label:
        raise HTTPException(status_code=422, detail="label: required")
    try:
        async with _LOCK:
            links = await lead_links.get_links()
            counts = await db.source_counts()
            code = lead_links.code_from_label(label, {x["code"] for x in links} | set(counts))
            links.append({"code": code, "label": label[:60], "where": (body.where or "").strip()[:200],
                          "who": (body.who or "").strip()[:200]})
            await lead_links.save_links(links)
        return {**(await _payload()), "created": code}
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("links_add", e)


@router.patch("/links/{code}")
async def patch_link(code: str, body: LinkPatch, _: dict = Depends(require_admin)) -> dict:
    _require_db()
    raw = body.model_dump(exclude_unset=True)
    if "label" in raw and not (raw["label"] or "").strip():
        raise HTTPException(status_code=422, detail="label: required")
    try:
        async with _LOCK:
            links = await lead_links.get_links()
            item = next((x for x in links if x["code"] == code), None)
            if not item:
                raise HTTPException(status_code=404, detail="Link not found")
            for k, v in raw.items():
                item[k] = (v or "").strip()[:60 if k == "label" else 200]
            await lead_links.save_links(links)
        return await _payload()
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("links_patch", e)


@router.delete("/links/{code}")
async def delete_link(code: str, _: dict = Depends(require_admin)) -> dict:
    _require_db()
    try:
        async with _LOCK:
            links = await lead_links.get_links()
            rest = [x for x in links if x["code"] != code]
            if len(rest) == len(links):
                raise HTTPException(status_code=404, detail="Link not found")
            if not rest:
                raise HTTPException(status_code=422, detail="keep at least one link")
            await lead_links.save_links(rest)
        return await _payload()
    except HTTPException:
        raise
    except Exception as e:
        await _alert_500("links_delete", e)
