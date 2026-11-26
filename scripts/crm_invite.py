"""Разовая ссылка, чтобы человек сам задал себе пароль для входа в CRM с компьютера (crm_auth.py).

Ссылка работает 3 дня и один раз; новая ссылка отменяет старую. Пароль мы не видим.
Забыли пароль — та же команда: новая ссылка, старый пароль остаётся до смены по ссылке.

    venv/bin/python -m scripts.crm_invite --user rita       # arina | anya | rita
"""
from __future__ import annotations

import argparse
import asyncio
import sys

sys.path.insert(0, ".")

import crm_auth  # noqa: E402
import db  # noqa: E402
from config import settings  # noqa: E402


def invite_link(login: str, token: str) -> str:
    base = settings.mini_app_url.rstrip("/") + "/"
    # токен — во фрагменте (#…): он не уходит на сервер и не попадает в логи nginx
    return f"{base}#invite={token}&u={login}"


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--user", required=True, choices=sorted(crm_auth.USERS))
    args = ap.parse_args()
    if not crm_auth._secret():
        print("ОШИБКА: в .env нет CRM_SESSION_SECRET (≥32 символов) — вход по паролю выключен")
        return 1
    await db.init_pool()
    try:
        token = await crm_auth.create_invite(args.user)
    finally:
        await db.close_pool()
    print(f"{crm_auth.USERS[args.user].name}: {invite_link(args.user, token)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
