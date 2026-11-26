"""Роуты входа в CRM по паролю: /api/mini/auth/* (crm_auth.py — логика, здесь только HTTP).

Все POST — с заголовком X-MM-CRM: 1 (фронт ставит всегда; чужой сайт без CORS не сможет).
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

import crm_auth
from mini_auth import CSRF_HEADER

logger = logging.getLogger("matchmatch.crm_auth_api")
router = APIRouter(prefix="/api/mini/auth", tags=["crm-auth"])

_LOCKED = "Слишком много попыток. Попробуй через 15 минут"


class LoginIn(BaseModel):
    login: str
    password: str


class SetPasswordIn(BaseModel):
    login: str
    token: str
    password: str


class ChangePasswordIn(BaseModel):
    old: str
    new: str


def client_ip(request: Request) -> str:
    """IP клиента: за nginx (запрос с loopback) — из X-Real-IP, который ставит nginx."""
    host = request.client.host if request.client else ""
    if host in ("127.0.0.1", "::1"):
        return request.headers.get("x-real-ip") or host
    return host


def _csrf(request: Request) -> None:
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status_code=403, detail="Missing CSRF header")


def _set_cookie(response: Response, value: str) -> None:
    response.set_cookie(crm_auth.COOKIE, value, max_age=crm_auth.SESSION_TTL, httponly=True, secure=True,
                        samesite="strict", path="/api/mini")


@router.get("/users")
async def users() -> dict:
    """Кнопки на экране входа: кто может войти."""
    return {"users": [{"login": u.login, "name": u.name} for u in crm_auth.USERS.values()]}


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response) -> dict:
    _csrf(request)
    ip = client_ip(request)
    u, cookie, status = await crm_auth.login(body.login, body.password, ip)
    if status == 429:
        raise HTTPException(status_code=429, detail=_LOCKED)
    if status == 503:
        raise HTTPException(status_code=503, detail="Вход по паролю пока не настроен")
    if u is None:
        raise HTTPException(status_code=401, detail="Неверный пароль")
    _set_cookie(response, cookie)
    logger.info("CRM: вход по паролю %s (%s)", u.login, ip)
    return {"ok": True, "login": u.login, "name": u.name}


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict:
    _csrf(request)
    response.delete_cookie(crm_auth.COOKIE, path="/api/mini", secure=True, httponly=True, samesite="strict")
    return {"ok": True}


@router.post("/set-password")
async def set_password(body: SetPasswordIn, request: Request, response: Response) -> dict:
    """По разовой ссылке: задать пароль и сразу войти."""
    _csrf(request)
    ip = client_ip(request)
    u = crm_auth.user(body.login)
    key = u.login if u else (body.login or "")[:32]
    if crm_auth.locked(key, ip):
        raise HTTPException(status_code=429, detail=_LOCKED)
    problem = crm_auth.password_problem(body.password)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    if u is None or not await crm_auth.use_invite(u.login, body.token):
        crm_auth.note_fail(key, ip)
        raise HTTPException(status_code=400, detail="Ссылка не работает или устарела. Попроси новую у Арины")
    await crm_auth.set_password(u.login, body.password)
    stored = await crm_auth._stored(u.login)
    cookie = crm_auth.make_session(u.login, crm_auth.password_version(stored))
    if cookie is None:
        raise HTTPException(status_code=503, detail="Вход по паролю пока не настроен")
    _set_cookie(response, cookie)
    logger.info("CRM: %s задала пароль по ссылке (%s)", u.login, ip)
    return {"ok": True, "login": u.login, "name": u.name}


@router.post("/change-password")
async def change_password(body: ChangePasswordIn, request: Request, response: Response) -> dict:
    """Сменить свой пароль (вошла по паролю). Другие сессии гаснут, эта — продолжается."""
    _csrf(request)
    u = await crm_auth.read_session(request.cookies.get(crm_auth.COOKIE))
    if u is None:
        raise HTTPException(status_code=401, detail="Войди заново")
    ip = client_ip(request)
    if crm_auth.locked(u.login, ip):
        raise HTTPException(status_code=429, detail=_LOCKED)
    if not crm_auth.check_password(body.old, await crm_auth._stored(u.login)):
        crm_auth.note_fail(u.login, ip)
        raise HTTPException(status_code=401, detail="Старый пароль неверный")
    problem = crm_auth.password_problem(body.new)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    await crm_auth.set_password(u.login, body.new)
    cookie = crm_auth.make_session(u.login, crm_auth.password_version(await crm_auth._stored(u.login)))
    if cookie:
        _set_cookie(response, cookie)
    logger.info("CRM: %s сменила пароль", u.login)
    return {"ok": True}
