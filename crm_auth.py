"""Вход в CRM с компьютера по паролю (владелица 2026-11-26: «каждый себе задаст пароль, под человека»).

Внутри Telegram CRM по-прежнему входит по initData (mini_auth). В браузере — логин (Арина / Аня / Рита) +
пароль. Пароль каждая задаёт сама по разовой ссылке (scripts/crm_invite.py), мы его не знаем.

Хранение — app_settings (без новой таблицы и миграции):
    crm_pwd:<login>     — "scrypt$<n>$<r>$<p>$<salt b64>$<hash b64>" (hashlib.scrypt, stdlib)
    crm_invite:<login>  — "<sha256 токена hex>$<unix срок>" — одноразовая ссылка, удаляется при использовании

Сессия — кука mm_crm = "<login>.<срок>.<версия>.<HMAC-SHA256>" на секрете CRM_SESSION_SECRET (.env):
HttpOnly, Secure, SameSite=Strict, 30 дней. Версия = метка пароля + crm_sess:<login>: смена пароля и «Выйти»
гасят все сессии этого человека (на всех устройствах).
Перебор: 5 неудач на логин или на IP за 15 минут → 429 на 15 минут и алерт Арине. Попытки одного логина идут
по очереди (замок) — параллельные запросы лимит не обходят.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass

import db
from config import settings

logger = logging.getLogger("matchmatch.crm_auth")


@dataclass(frozen=True)
class CrmUser:
    login: str
    name: str
    tg_id: int        # тот же id, что в Telegram: действия в CRM подписываются одинаково из обоих входов


USERS: dict[str, CrmUser] = {
    "arina": CrmUser("arina", "Арина", 1009982311),
    "anya": CrmUser("anya", "Аня", 6757251513),
    "rita": CrmUser("rita", "Рита", 7421556718),
}

COOKIE = "mm_crm"
SESSION_TTL = 30 * 24 * 3600
INVITE_TTL = 3 * 24 * 3600
MIN_PASSWORD = 8
MAX_PASSWORD = 128
FAIL_LIMIT = 5
FAIL_WINDOW = 15 * 60
_SCRYPT = (2 ** 14, 8, 1)

# неудачные попытки: ключ ("login", x) / ("ip", x) → список моментов (в памяти процесса; рестарт — сброс)
_fails: dict[tuple[str, str], list[float]] = {}


def user(login: str | None) -> CrmUser | None:
    return USERS.get((login or "").strip().lower())


# ===== пароль =====

def hash_password(password: str) -> str:
    n, r, p = _SCRYPT
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


async def check_password_async(password: str, stored: str | None) -> bool:
    """scrypt — в отдельном потоке: не держим цикл событий бота."""
    return await asyncio.to_thread(check_password, password, stored)


def check_password(password: str, stored: str | None) -> bool:
    try:
        algo, n, r, p, salt_b64, h_b64 = (stored or "").split("$")
        if algo != "scrypt":
            return False
        h = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p),
                           dklen=32)
        return hmac.compare_digest(h, base64.b64decode(h_b64))
    except Exception:
        return False


def password_version(stored: str | None, nonce: str = "") -> str:
    """Короткая метка пароля (из соли) и выхода (crm_sess): сменили пароль или вышли — старые сессии не проходят."""
    try:
        return hashlib.sha256((stored.split("$")[4] + "|" + (nonce or "")).encode()).hexdigest()[:12]
    except Exception:
        return ""


async def current_version(login: str) -> str:
    """Версия сессии сейчас: пароль + метка последнего выхода."""
    s = await db.get_settings([f"crm_pwd:{login}", f"crm_sess:{login}"])
    if not s.get(f"crm_pwd:{login}"):
        return ""
    return password_version(s.get(f"crm_pwd:{login}"), s.get(f"crm_sess:{login}") or "")


async def logout_everywhere(login: str) -> None:
    """«Выйти»: все сессии этого человека гаснут (кука могла утечь — выходим везде)."""
    await db.set_setting(f"crm_sess:{login}", secrets.token_hex(8))


def password_problem(password: str) -> str | None:
    """Текст ошибки для формы или None."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        return f"Пароль — минимум {MIN_PASSWORD} символов"
    if len(password) > MAX_PASSWORD:
        return "Пароль слишком длинный"
    return None


async def _stored(login: str) -> str | None:
    return (await db.get_settings([f"crm_pwd:{login}"])).get(f"crm_pwd:{login}")


async def set_password(login: str, password: str) -> None:
    await db.set_setting(f"crm_pwd:{login}", hash_password(password))


# ===== разовая ссылка =====

async def create_invite(login: str, now: float | None = None) -> str:
    """Новый токен (старый перестаёт работать). Возвращает сам токен — в ссылку."""
    now = now or time.time()
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    await db.set_setting(f"crm_invite:{login}", f"{digest}${int(now + INVITE_TTL)}")
    return token


async def invite_ok(login: str, token: str, now: float | None = None) -> bool:
    """Токен верный и не истёк (не гасит: гасим после успешной записи пароля — burn_invite)."""
    now = now or time.time()
    key = f"crm_invite:{login}"
    raw = (await db.get_settings([key])).get(key) or ""
    try:
        digest, exp = raw.split("$")
        return (hmac.compare_digest(digest.encode(), hashlib.sha256((token or "").encode()).hexdigest().encode())
                and now < int(exp))
    except (ValueError, TypeError):
        return False


async def burn_invite(login: str) -> None:
    await db.set_setting(f"crm_invite:{login}", "")


async def use_invite(login: str, token: str, now: float | None = None) -> bool:
    """Проверить и сразу погасить (одноразовая)."""
    ok = await invite_ok(login, token, now)
    if ok:
        await burn_invite(login)
    return ok


# ===== сессия =====

def _secret() -> bytes | None:
    s = (getattr(settings, "crm_session_secret", "") or "").strip()
    return s.encode() if len(s) >= 32 else None


def _sign(payload: str, secret: bytes) -> str:
    return hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()


def make_session(login: str, pwver: str, now: float | None = None) -> str | None:
    secret = _secret()
    if not secret:
        logger.error("CRM_SESSION_SECRET не задан (или короче 32) — вход по паролю выключен")
        return None
    payload = f"{login}.{int((now or time.time()) + SESSION_TTL)}.{pwver}"
    return f"{payload}.{_sign(payload, secret)}"


async def read_session(cookie: str | None, now: float | None = None) -> CrmUser | None:
    """Пользователь из куки или None (подпись, срок, пароль не меняли)."""
    secret = _secret()
    if not secret or not cookie:
        return None
    try:
        login, exp, pwver, sig = cookie.split(".")
    except ValueError:
        return None
    try:
        # байты: строка из куки может быть не-ASCII — compare_digest на str тогда бросает TypeError
        if not hmac.compare_digest(sig.encode(), _sign(f"{login}.{exp}.{pwver}", secret).encode()):
            return None
    except (TypeError, UnicodeError):
        return None
    u = user(login)
    if u is None or not exp.isdigit() or (now or time.time()) >= int(exp):
        return None
    ver = await current_version(u.login)
    if not ver or not hmac.compare_digest(pwver.encode(), ver.encode()):
        return None
    return u


def as_admin(u: CrmUser) -> dict:
    """Тот же вид, что у пользователя из Telegram initData (mini_api подписывает действия username)."""
    return {"id": u.tg_id, "first_name": u.name, "username": u.login, "via": "password"}


# ===== перебор =====

def _recent(key: tuple[str, str], now: float) -> list[float]:
    lst = [t for t in _fails.get(key, []) if now - t < FAIL_WINDOW]
    if lst:
        _fails[key] = lst
    else:
        _fails.pop(key, None)
    return lst


def locked(login: str, ip: str, now: float | None = None) -> bool:
    now = now or time.time()
    return any(len(_recent(k, now)) >= FAIL_LIMIT for k in (("login", login), ("ip", ip)))


def note_fail(login: str, ip: str, now: float | None = None) -> bool:
    """Записать неудачу; True — именно сейчас дошли до блокировки (алерт один раз)."""
    now = now or time.time()
    hit = False
    for k in (("login", login), ("ip", ip)):
        lst = _recent(k, now)
        lst.append(now)
        _fails[k] = lst
        hit = hit or len(lst) == FAIL_LIMIT
    if len(_fails) > 5000:            # не растём бесконечно
        for k in list(_fails):
            _recent(k, now)
    return hit


def note_ok(login: str, ip: str) -> None:
    _fails.pop(("login", login), None)
    _fails.pop(("ip", ip), None)


_locks: dict[str, asyncio.Lock] = {}


def attempt_lock(key: str) -> asyncio.Lock:
    """Попытки входа одного логина — по очереди: иначе пачка параллельных запросов проходит проверку лимита
    раньше, чем запишется первая неудача (ревью 2026-11-26)."""
    lk = _locks.get(key)
    if lk is None:
        lk = _locks[key] = asyncio.Lock()
    return lk


async def login(login_raw: str, password: str, ip: str) -> tuple[CrmUser | None, str | None, int]:
    """(пользователь, кука, http-статус). Неверный логин и пароль — одна и та же ошибка."""
    u = user(login_raw)
    key = u.login if u else "?"           # чужие логины — общий замок и счётчик (не плодим ключи)
    async with attempt_lock(key):
        if locked(key, ip):
            return None, None, 429
        stored = await _stored(u.login) if u else None
        if not u or not await check_password_async(password or "", stored):
            if note_fail(key, ip):
                import escalation
                await escalation.notify_dev(f"🔐 CRM: 5 неверных паролей подряд (логин {key}, IP {ip}). "
                                            "Вход заблокирован на 15 минут.")
            return None, None, 401
        cookie = make_session(u.login, await current_version(u.login))
        if cookie is None:
            return None, None, 503
        note_ok(key, ip)
        return u, cookie, 200
