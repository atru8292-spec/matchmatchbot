"""Вебхук бота для лидов в Telegram (2026-11-25): показать / подключить / отключить.

Запуск на сервере (токен и секрет берутся из .env, на экран не выводятся):
    venv/bin/python -m scripts.tg_lead_webhook            # показать состояние (ничего не меняет)
    venv/bin/python -m scripts.tg_lead_webhook --set      # подключить на PUBLIC_BASE_URL
    venv/bin/python -m scripts.tg_lead_webhook --delete   # отключить (сообщения копятся у Telegram)

URL вебхука: <PUBLIC_BASE_URL>/webhook/tglead/<TG_LEAD_WEBHOOK_SECRET>; тот же секрет Telegram
шлёт в заголовке X-Telegram-Bot-Api-Secret-Token (проверяет main.tglead_webhook).
Берём только message — правки, группы, реакции боту не нужны.
"""
from __future__ import annotations

import argparse
import asyncio
import sys

import tg_channel
from config import settings

DEFAULT_BASE_URL = "https://2-26-71-254.sslip.io"


async def _info() -> None:
    me = await tg_channel._call("getMe", {})
    info = await tg_channel._call("getWebhookInfo", {})
    url = info.get("url") or ""
    print(f"бот: @{me.get('username')} ({me.get('first_name')})")
    print(f"вступление в группы: {'разрешено — отключи в @BotFather /setjoingroups' if me.get('can_join_groups') else 'запрещено'}")
    # секрет в URL не печатаем
    print(f"вебхук: {url.rsplit('/', 1)[0] + '/<секрет>' if url else 'не подключён'}")
    print(f"ждут доставки: {info.get('pending_update_count')}")
    if info.get("last_error_message"):
        print(f"последняя ошибка: {info.get('last_error_message')}")
    print(f"тестеры: {len(settings.tg_lead_tester_keys)}; открыт для всех: {settings.tg_lead_open}")


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", action="store_true", help="подключить вебхук")
    ap.add_argument("--delete", action="store_true", help="отключить вебхук")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    args = ap.parse_args()
    if not settings.tg_lead_bot_token:
        print("TG_LEAD_BOT_TOKEN не задан в .env")
        return 1
    if args.set:
        secret = settings.tg_lead_webhook_secret
        if len(secret) < 16 or not secret.replace("-", "").replace("_", "").isalnum():
            print("TG_LEAD_WEBHOOK_SECRET пуст/короткий/с недопустимыми символами (нужно ≥16, A-Z a-z 0-9 _ -)")
            return 1
        await tg_channel._call("setWebhook", {
            "url": f"{args.base_url.rstrip('/')}/webhook/tglead/{secret}",
            "secret_token": secret,
            "allowed_updates": ["message"],
            "max_connections": 10,
        })
        print("вебхук подключён")
    elif args.delete:
        await tg_channel._call("deleteWebhook", {"drop_pending_updates": False})
        print("вебхук отключён")
    await _info()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
