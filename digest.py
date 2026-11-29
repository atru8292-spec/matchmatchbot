"""Сводки в Telegram (документ Риты, владелица 2026-11-28: «делаем хорошие сводки»).

Каждое утро с 8:00 по Мехико, один раз в день, в личный чат ботом «Лиды»:
- Рите — её день: звонки на сегодня, задачи на сегодня и просроченные, кто из её лидов ждет ответа.
  Пустой день — сообщения нет.
- Ане — её звонки, кто ждет ответа, сколько фото или Instagram ждут проверки (без задач) и итоги вчера (новые лиды, звонки, покупки, деньги,
  откуда пришли, команда сегодня) одним сообщением, каждый день.
1-го числа Ане — итоги прошлого месяца со ссылкой на отчет. Арине (разработка) утренних сводок нет (2026-11-29).

Кому слать — CRM-пользователи (crm_auth.USERS, тот же Telegram id). Отметка «отправлено» — app_settings
digest_sent:<дата>:<кто>: рестарт и следующий тик не повторят.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone

import db
import escalation
from agenda import CDMX
from config import settings

logger = logging.getLogger("matchmatch.digest")

HOUR, HOUR_TO = 8, 12         # с 8:00 до 12:00 по Мехико (позже «доброе утро» не шлем)
SENT_KEY = "digest_sent:{day}:{who}"
# Итоги дня и месяца — Ане (владелица 2026-11-29: «я просто разработчик, отчеты им не приходят»): в одном сообщении
# с её планом на день. Разработке (Арина) утренних сводок нет, только техсводки (tech_report).
OWNER = "anya"
SIN_SVODKI = frozenset({"arina"})
PHOTOS_BY = "Аня"             # кто проверяет фото и Instagram
MES = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
       "декабря")
MES_NOM = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь",
           "декабрь")
PRODUCT = {"agency": "агентство", "event": "ивент"}
MAX_LINES = 8


def _day(d: date) -> str:
    return f"{d.day} {MES[d.month - 1]}"


def _hhmm(dt: datetime) -> str:
    return dt.astimezone(CDMX).strftime("%H:%M")


def _money(rows: list[dict]) -> str:
    parts = []
    for r in rows:
        amt = float(r.get("amount") or 0)
        if not amt:
            continue
        cur = (r.get("currency") or "").upper()
        parts.append(f"${amt:,.0f} USD" if cur == "USD" else f"{amt:,.0f} {'песо' if cur == 'MXN' else cur}".strip())
    return ", ".join(parts)


def _bounds(d: date) -> tuple[datetime, datetime]:
    start = datetime.combine(d, time(0, 0), CDMX)
    return start, start + timedelta(days=1)


async def _labels() -> dict[str, str]:
    import lead_links
    return {x["code"]: x["label"] for x in await lead_links.get_links()}


# Ане задачи в сводке не нужны (владелица 2026-11-29: «Ане не надо задачи, только алерты и важное»)
SIN_TAREAS = frozenset({PHOTOS_BY})


async def person_text(name: str, today: date) -> str | None:
    """Утро человека из команды. Ничего нет — None (не пишем)."""
    start, end = _bounds(today)
    calls = [c for c in await db.digest_calls(start, end) if (c.get("assignee") or c.get("owner")) == name]
    con_tareas = name not in SIN_TAREAS
    t_today = await db.list_tasks("today", start, end, assignee=name) if con_tareas else []
    t_over = await db.list_tasks("overdue", start, end, assignee=name) if con_tareas else []
    waiting = (await db.list_leads_page(waiting=True, owner=name, limit=1))["total"]
    photos = await db.photo_review_count() if name == PHOTOS_BY else 0   # фото проверяет Аня
    if not (calls or t_today or t_over or waiting or photos):
        return None
    lines = [f"☀️ {name}, доброе утро! План на {_day(today)}"]
    if calls:
        lines += ["", f"📞 Звонки: {len(calls)}"]
        lines += [f"{_hhmm(c['videocall_at'])} {c.get('name') or 'лид'}" for c in calls[:MAX_LINES]]
    if t_today:
        lines += ["", f"✅ Задачи на сегодня: {len(t_today)}"]
        lines += [f"• {t['title'][:200]}" + (f", {t['lead_name']}" if t.get("lead_name") else "") for t in t_today[:MAX_LINES]]
    if t_over:
        lines += ["", f"⏰ Просрочено: {len(t_over)}"]
        lines += [f"• {t['title'][:200]}" + (f", {t['lead_name']}" if t.get("lead_name") else "")
                  + (f" (с {_day(t['due_at'].astimezone(CDMX).date())})" if t.get("due_at") else "")
                  for t in t_over[:MAX_LINES]]
    if waiting:
        lines += ["", f"💬 Ждут твоего ответа: {waiting}"]
    if photos:
        lines.append(f"📸 Ждут проверки фото или Instagram: {photos}")
    lines += ["", f"🗂 CRM: {settings.mini_app_url.rstrip('/')}/"]
    return "\n".join(lines)


async def owner_text(today: date) -> str:
    """Арине: итоги вчера и команда сегодня (всегда, даже если вчера было тихо)."""
    y_start, y_end = _bounds(today - timedelta(days=1))
    start, end = _bounds(today)
    tot = await db.digest_totals(y_start, y_end, exclude_phones=sorted(await db.bypass_phone_set()))
    labels = await _labels()
    lines = [f"📊 Итоги за {_day(today - timedelta(days=1))}",
             f"Новых лидов: {tot['new']}", f"Звонков было: {tot['calls']}"]
    won = ", ".join(f"{PRODUCT.get(w['product'], w['product'])} {w['n']}" for w in tot["won"])
    lines.append(f"Купили: {won or 0}")
    money = _money(tot["money"])
    lines.append(f"Пришло денег: {money or 0}")
    src = [s for s in tot["sources"] if s["n"]]
    if src and any(s["code"] for s in src):
        lines.append("Откуда пришли: " + ", ".join(
            f"{labels.get(s['code'], s['code']) if s['code'] else 'без ссылки'} {s['n']}" for s in src[:6]))
    calls = await db.digest_calls(start, end)
    over = await db.list_tasks("overdue", start, end, limit=500)
    waiting = (await db.list_leads_page(waiting=True, limit=1))["total"]
    lines += ["", f"Сегодня: звонков {len(calls)}, просроченных задач {len(over)}, ждут ответа {waiting}",
              f"🗂 CRM: {settings.mini_app_url.rstrip('/')}/"]
    return "\n".join(lines)


async def month_text(today: date) -> str:
    """1-го числа: итоги прошлого месяца."""
    first = today.replace(day=1)
    prev = (first - timedelta(days=1)).replace(day=1)
    start = datetime.combine(prev, time(0, 0), CDMX)
    end = datetime.combine(first, time(0, 0), CDMX)
    tot = await db.digest_totals(start, end, exclude_phones=sorted(await db.bypass_phone_set()))
    labels = await _labels()
    won = ", ".join(f"{PRODUCT.get(w['product'], w['product'])} {w['n']}" for w in tot["won"])
    lines = [f"🗓 Отчет за {MES_NOM[prev.month - 1]} готов",
             f"Новых лидов: {tot['new']}", f"Звонков было: {tot['calls']}",
             f"Купили: {won or 0}", f"Пришло денег: {_money(tot['money']) or 0}"]
    src = [s for s in tot["sources"] if s["n"] and s["code"]]
    if src:
        lines.append("Лучшие источники: " + ", ".join(f"{labels.get(s['code'], s['code'])} {s['n']}" for s in src[:3]))
    lines.append(f"Весь отчет: {settings.mini_app_url.rstrip('/')}/?tab=stats")
    return "\n".join(lines)


async def _once(key: str) -> bool:
    """Уже отправляли сегодня — False. Отметку ставим до отправки: два процесса не пришлют дважды."""
    return await db.claim_setting(key, "1")


async def _send(key: str, tg_id: int, text: str | None) -> bool:
    """Отметка уже взята. Пустой день — отметка остается (позже «доброе утро» не шлем). Telegram не принял —
    отметку снимаем: следующий тик в окне попробует еще раз (ревью 2026-11-28)."""
    if not text:
        return False
    if await escalation.send_personal(tg_id, text):
        return True
    await db.set_setting(key, "0")
    return False


async def run(now: datetime | None = None) -> int:
    """Шаг планировщика: утренние сводки и итоги месяца. Вернуть число отправленных сообщений."""
    from crm_auth import USERS
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(CDMX)
    if not HOUR <= local.hour < HOUR_TO:
        return 0
    today = local.date()
    sent = 0
    for login, u in USERS.items():
        try:
            key = SENT_KEY.format(day=today.isoformat(), who=login)
            if not await _once(key):
                continue                                  # сегодня уже было
            if login in SIN_SVODKI:
                continue
            if login == OWNER:
                plan = await person_text(u.name, today)
                # её план (без строки CRM — она будет в конце итогов) и итоги вчера одним сообщением
                plan = "\n".join(x for x in (plan or "").split("\n") if not x.startswith("🗂 CRM:")).strip()
                text = "\n\n".join(x for x in (plan, await owner_text(today)) if x)
            else:
                text = await person_text(u.name, today)
            if await _send(key, u.tg_id, text):
                sent += 1
        except Exception as e:
            logger.exception("сводка для %s не ушла", login)
            await escalation.notify_error("digest.person", f"{login}: {e!r}")
    if today.day == 1:
        try:
            owner = USERS.get(OWNER)
            key = SENT_KEY.format(day=today.isoformat(), who="month")
            if owner and await _once(key):
                if await _send(key, owner.tg_id, await month_text(today)):
                    sent += 1
        except Exception as e:
            logger.exception("итоги месяца не ушли")
            await escalation.notify_error("digest.month", repr(e))
    return sent
