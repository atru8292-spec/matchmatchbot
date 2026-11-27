"""Включение бота с границей запуска (решение владелицы 2026-10-26).

При включении (bot_paused 1 → 0) бот не отвечает на то, что пришло раньше момента включения: ни на
непрочитанное, ни на прочитанное без ответа. Граница — app_settings.bot_live_since (UTC, ISO),
ставится одной транзакцией вместе с bot_paused = 0 (scripts/go_live.py, тумблер мини-CRM, кнопка
«Да, включить» в Telegram — все через activar).

Время сообщения — по Wazzup (meta.received_at), а не момент вебхука: так сообщение, которое пришло до
включения и ждало склейки серии, или поздняя досылка Wazzup ответа не получат (main).

Лиды, писавшие до границы и оставшиеся без ответа, — Ане: ей и Арине ровно один раз уходит список
(числа, дни, кнопки «Карточка»; без имён, телефонов и текстов). Флаг bot_live_digest_for = граница,
для которой список уже ушёл: рестарт его не повторяет, новое включение — новая граница, новый список.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import db
import escalation
from config import settings
from phones import canonical_phone

logger = logging.getLogger("matchmatch.golive")

LIVE_KEY = "bot_live_since"            # граница запуска (UTC ISO)
FROM_KEY = "bot_live_pause_from"       # начало паузы, которую сняли (для списка)
DIGEST_KEY = "bot_live_digest_for"     # для какой границы список уже ушёл
MAX_BOTONES = 10
SIN_INICIO_PAUSA = timedelta(days=30)  # начала паузы нет — список за 30 дней до границы
MX = ZoneInfo("America/Mexico_City")


def parse(raw) -> datetime | None:
    """ISO из app_settings → aware datetime (UTC). Пусто или мусор — None."""
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        logger.warning("golive: кривое значение границы %r", raw)
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def live_since() -> datetime | None:
    """Текущая граница запуска. Сбой чтения пробрасывается (main решает, что делать)."""
    return parse((await db.get_settings([LIVE_KEY])).get(LIVE_KEY))


def anterior(t: datetime | None, live: datetime | None) -> bool:
    """Сообщение пришло раньше границы. Ровно на границе — уже после (бот отвечает)."""
    return bool(live and t and t < live)


# ───────────────────────── список Ане и Арине ─────────────────────────

async def resumen(since: datetime, until: datetime) -> dict:
    """Кто писал в [since, until) и остался без ответа (без тестовых номеров, whitelist,
    do_not_contact). Только числа и номера для кнопок (номера в текст не идут)."""
    try:
        bypass = await db.bypass_phone_set()
    except Exception:
        bypass = settings.silent_bypass_set
    rows = [r for r in await db.unanswered_before(since, until)
            if canonical_phone(r["phone"]) not in bypass]
    dias = Counter(r["last_in"].astimezone(MX).date().isoformat() for r in rows)
    return {"total": len(rows), "manual": sum(1 for r in rows if r.get("manual")),
            "mensajes": sum(int(r.get("n") or 0) for r in rows),
            "por_dia": sorted(dias.items()), "phones": [r["phone"] for r in rows],
            "desde": since, "hasta": until}


def texto(res: dict) -> str:
    """Текст списка: только числа и даты."""
    if not res["total"]:
        return ("▶️ Бот включён. Лидов, которые писали до включения и остались без ответа, нет.")
    lines = [f"▶️ Бот включён. До включения писали и остались без ответа: {res['total']} лид(ов)"
             + (f", из них в ручном режиме: {res['manual']}" if res["manual"] else "") + ".",
             "Бот им на старые сообщения не ответит, они твои. Напишут снова — бот ответит на новое.",
             "По дню последнего сообщения:"]
    lines += [f"• {d[8:10]}.{d[5:7]}: {n}" for d, n in reversed(res["por_dia"])]
    if res["total"] > MAX_BOTONES:
        lines.append(f"Ниже карточки первых {MAX_BOTONES}, остальные — в CRM.")
    return "\n".join(lines)


def teclado(res: dict) -> dict | None:
    """До 10 кнопок «Карточка» (номер только в callback, не в тексте) и ссылка на CRM для остальных."""
    if not res["total"]:
        return None
    rows = [[escalation._btn(f"📇 Карточка {i}", "card", p)]
            for i, p in enumerate(res["phones"][:MAX_BOTONES], 1)]
    if res["total"] > MAX_BOTONES:
        rows.append([{"text": f"🗂 Остальные {res['total'] - MAX_BOTONES} — в CRM", "url": settings.mini_app_url}])
    return {"inline_keyboard": rows}


async def enviar_lista() -> bool:
    """Отправить список для текущей границы, если ещё не уходил. True — отправили сейчас.
    Вызывается после включения (activar) и из планировщика (если процесс упал между включением
    и отправкой). Флаг ставится до отправки (без гонки двух процессов); сбой отправки — флаг снят,
    следующий тик повторит."""
    s = await db.get_settings(["bot_paused", LIVE_KEY, FROM_KEY, DIGEST_KEY])
    live = parse(s.get(LIVE_KEY))
    if s.get("bot_paused") == "1" or live is None or s.get(DIGEST_KEY) == s.get(LIVE_KEY):
        return False
    if not await db.claim_setting(DIGEST_KEY, s[LIVE_KEY]):
        return False
    try:
        since = parse(s.get(FROM_KEY)) or live - SIN_INICIO_PAUSA
        res = await resumen(since, live)
        # только разработке (Арине), Ане — нет: «не пиши Ане такое» (владелица 2026-11-27)
        if not await escalation.send_dev(texto(res), teclado(res)):
            raise RuntimeError("список не дошёл")
    except Exception as e:
        logger.exception("golive: список при включении не ушёл")
        await db.set_setting(DIGEST_KEY, "")
        await escalation.notify_error("golive.enviar_lista", repr(e))
        return False
    logger.warning("golive: список при включении ушёл (%d лидов)", res["total"])
    return True


# ───────────────────────── включение ─────────────────────────

async def plan(now: datetime | None = None) -> dict:
    """Что сделает включение (для --dry-run): граница, начало паузы, список — без записи."""
    now = now or datetime.now(timezone.utc)
    s = await db.get_settings(["bot_paused", LIVE_KEY])
    pause_from = await db.setting_updated_at("bot_paused") if s.get("bot_paused") == "1" else None
    since = pause_from or now - SIN_INICIO_PAUSA
    return {"bot_paused": s.get("bot_paused"), "live_since_actual": s.get(LIVE_KEY),
            "live_since_nuevo": now, "pause_from": pause_from, "resumen": await resumen(since, now)}


async def activar(actor: str, now: datetime | None = None) -> datetime | None:
    """Включить бота: bot_paused = 0 и граница запуска = сейчас, одной транзакцией; потом список
    Ане и Арине (один раз). Начало паузы (updated_at ключа bot_paused) сохраняем для списка.
    None — бот уже был включён, ничего не сделано."""
    now = now or datetime.now(timezone.utc)
    # граница ставится, только если бот правда был на паузе — проверка и запись в одной транзакции:
    # двойной клик или тумблер и Telegram сразу не сдвигают границу и не шлют второй список (ревью)
    if not await db.activate_live(now.isoformat(), LIVE_KEY, FROM_KEY):
        logger.info("golive: бот уже включён (%s) — граница не меняется", actor)
        return None
    logger.warning("golive: бот включён (%s), граница %s", actor, now.isoformat())
    try:
        await enviar_lista()
    except Exception:
        logger.exception("golive: список после включения — повторит планировщик")
    return now
