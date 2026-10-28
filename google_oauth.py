"""Вход Ани в Google через OAuth (2026-10-28): бот создаёт звонки от её имени — со ссылкой Meet и лидом в гостях.

Сервисный аккаунт без делегирования домена Workspace не может создать Meet и пригласить гостей в личном gmail,
поэтому нужен refresh token владелицы календаря. Как получить:
  1. На сервере: venv/bin/python -m scripts.google_oauth_link — печатает одноразовую ссылку (живёт 7 дней).
  2. Аня открывает её, входит своей почтой и жмёт «Разрешить» — видит «Готово, можно закрыть».
  3. /oauth/google/callback сам меняет код на токен, проверяет чтением календаря и сохраняет файл (права 600).

Файлы — в settings.google_oauth_dir (вне git). Секреты (client_secret, refresh token, код) не логируются.
Токен перестал работать (отозван, invalid_grant) — gcal уходит на сервисный аккаунт без Meet, а владелице
приходит алерт «Доступ Google к календарю Ани слетел…» не чаще раза в сутки (alert_access_lost).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
import urllib.parse
from datetime import datetime, timezone
from html import escape
from typing import Optional

import httpx
from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

from config import settings

logger = logging.getLogger("matchmatch.google_oauth")

SCOPE = "https://www.googleapis.com/auth/calendar.events"
LINK_TTL_SEC = 7 * 24 * 3600
ALERT_EVERY_SEC = 24 * 3600
ALERT_TEXT = "Доступ Google к календарю Ани слетел, нужно заново нажать Разрешить"

router = APIRouter()


# ===== Файлы =====

def _path(name: str) -> str:
    return os.path.join(settings.google_oauth_dir, name)


def client_path() -> str:
    return _path("google-oauth-web-client.json")


def token_path() -> str:
    return _path("google-oauth-token.json")


def _state_path() -> str:
    return _path("google-oauth-state.json")


def _alert_path() -> str:
    return _path("google-oauth-alert.txt")


def _write_private(path: str, text: str) -> None:
    """Записать файл с правами 600 атомарно (временный файл + rename)."""
    tmp = f"{path}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def _client() -> dict:
    with open(client_path()) as f:
        return json.load(f)["web"]


def redirect_uri() -> str:
    return _client()["redirect_uris"][0]


def has_token() -> bool:
    return os.path.isfile(token_path())


def load_credentials():
    """google.oauth2 Credentials Ани из файлов (access token получит сам при первом запросе). Нет файла — None."""
    if not has_token():
        return None
    from google.oauth2.credentials import Credentials
    with open(token_path()) as f:
        tok = json.load(f)
    c = _client()
    return Credentials(token=None, refresh_token=tok["refresh_token"], token_uri=c["token_uri"],
                       client_id=c["client_id"], client_secret=c["client_secret"], scopes=[SCOPE])


# ===== Ссылка для входа =====

def new_link(base_url: str | None = None) -> str:
    """Одноразовая ссылка для Ани: state и PKCE-verifier — в файле состояния (600), живёт LINK_TTL_SEC."""
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    _write_private(_state_path(), json.dumps({"state": state, "verifier": verifier,
                                              "expires": time.time() + LINK_TTL_SEC}))
    base = base_url or redirect_uri().rsplit("/oauth/", 1)[0]
    return f"{base}/oauth/google/start?s={state}"


def _pending(state: str | None) -> dict | None:
    """Ожидающий вход по state: совпал и не истёк — запись, иначе None."""
    try:
        with open(_state_path()) as f:
            p = json.load(f)
    except (OSError, ValueError):
        return None
    if not state or not hmac.compare_digest(str(p.get("state", "")).encode(), state.encode()):
        return None
    if time.time() > float(p.get("expires", 0)):
        return None
    return p


def auth_url(p: dict) -> str:
    c = _client()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(p["verifier"].encode()).digest()).rstrip(b"=").decode()
    return c["auth_uri"] + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect_uri(), "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": p["state"],
        "code_challenge": challenge, "code_challenge_method": "S256",
        "login_hint": settings.google_calendar_id,
    })


# ===== Страницы =====

def _page(title: str, text: str, status: int = 200) -> HTMLResponse:
    html = ("<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'><title>MatchMatch</title>"
            "<style>body{font-family:-apple-system,system-ui,sans-serif;background:#fff;color:#222;"
            "display:flex;min-height:90vh;align-items:center;justify-content:center;margin:0 16px}"
            "div{max-width:420px;text-align:center}h1{font-size:24px}p{font-size:17px;line-height:1.5}</style>"
            f"</head><body><div><h1>{escape(title)}</h1><p>{escape(text)}</p></div></body></html>")
    return HTMLResponse(html, status_code=status)


_LINK_DEAD = ("Ссылка устарела", "Попросите новую ссылку для входа.")


@router.get("/oauth/google/start")
async def oauth_start(s: Optional[str] = None):
    p = _pending(s)
    if p is None:
        return _page(*_LINK_DEAD, status=400)
    return RedirectResponse(auth_url(p), status_code=302)


async def _exchange(code: str, verifier: str) -> dict:
    """Код → токены (POST token_uri). Ответ Google не логируется (в нём токены)."""
    c = _client()
    async with httpx.AsyncClient(timeout=20) as http:
        r = await http.post(c["token_uri"], data={
            "code": code, "client_id": c["client_id"], "client_secret": c["client_secret"],
            "redirect_uri": redirect_uri(), "grant_type": "authorization_code", "code_verifier": verifier})
    if r.status_code != 200:
        raise RuntimeError(f"обмен кода: HTTP {r.status_code}")
    return r.json()


def _check_calendar_sync(refresh_token: str) -> str:
    """Проверка токена чтением календаря бота: accessRole Ани в нём (owner/writer). Иначе — исключение."""
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    c = _client()
    creds = Credentials(token=None, refresh_token=refresh_token, token_uri=c["token_uri"],
                        client_id=c["client_id"], client_secret=c["client_secret"], scopes=[SCOPE])
    cal = build("calendar", "v3", credentials=creds, cache_discovery=False)
    res = cal.events().list(calendarId=settings.google_calendar_id, maxResults=1, singleEvents=True).execute()
    role = res.get("accessRole") or ""
    if role not in ("owner", "writer"):
        raise RuntimeError(f"нет права менять календарь (accessRole={role or 'нет'})")
    return role


@router.get("/oauth/google/callback")
async def oauth_callback(state: Optional[str] = None, code: Optional[str] = None,
                         error: Optional[str] = None):
    import asyncio
    p = _pending(state)
    if p is None:
        return _page(*_LINK_DEAD, status=400)
    if error or not code:
        logger.warning("google_oauth: вход не завершён (%s)", error or "нет кода")
        return _page("Доступ не выдан", "Откройте ссылку ещё раз и нажмите «Разрешить».", status=400)
    try:
        tok = await _exchange(code, p["verifier"])
        refresh = tok.get("refresh_token")
        if not refresh:
            raise RuntimeError("Google не выдал refresh token")
        if SCOPE not in (tok.get("scope") or "").split():
            raise RuntimeError("не выдан доступ к событиям календаря")
        role = await asyncio.to_thread(_check_calendar_sync, refresh)
    except Exception as e:
        logger.error("google_oauth: токен не принят: %s", e)
        return _page("Не получилось", "Войдите почтой, в которой календарь MatchMatch, и нажмите «Разрешить». "
                     "Если не выходит, напишите Арине.", status=400)
    _write_private(token_path(), json.dumps({
        "refresh_token": refresh, "scope": tok.get("scope", ""),
        "saved_at": datetime.now(timezone.utc).isoformat()}))
    try:
        os.remove(_state_path())        # ссылка одноразовая
    except OSError:
        pass
    import gcal
    gcal.reset_owner()                  # новый токен — сразу в работу, без рестарта
    logger.info("google_oauth: токен Ани сохранён (календарь %s, accessRole=%s)", settings.google_calendar_id, role)
    return _page("Готово, можно закрыть", "Календарь MatchMatch подключён.")


# ===== Алерт «доступ слетел» =====

def _alert_due(now: float) -> bool:
    try:
        with open(_alert_path()) as f:
            last = float(f.read().strip() or 0)
    except (OSError, ValueError):
        last = 0.0
    return now - last >= ALERT_EVERY_SEC


async def alert_access_lost(reason: str) -> None:
    """Алерт владелице (личный чат алертов) — не чаще раза в сутки; отметка в файле переживает рестарт."""
    now = time.time()
    if not _alert_due(now):
        logger.warning("google_oauth: доступ слетел (%s), алерт уже был за сутки", reason)
        return
    try:
        _write_private(_alert_path(), str(now))
    except OSError:
        logger.exception("google_oauth: не записала отметку алерта")
    logger.error("google_oauth: доступ к календарю слетел: %s", reason)
    import escalation
    if not await escalation._send_telegram(settings.tg_alerts_bot_token, settings.tg_alerts_chat_id, ALERT_TEXT):
        try:                            # не дошёл — отметку снять, следующий сбой попробует снова
            os.remove(_alert_path())
        except OSError:
            pass
