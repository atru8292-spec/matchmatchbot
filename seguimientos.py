"""Свои фоллоу апы из CRM (владелица 2026-12-02: «отдельную вкладку фоллоу апы… чтобы в целом можно было добавить
там условие и текст и фото»).

Правило = кому (интерес, этапы) + когда (N дней тишины лида или N дней на этапе) + текст (+ до 3 фото/видео).
Хранится в app_settings «custom_followups» (JSON), схему не трогаем. Отметка «ушло» — leads.extra_data.cfu.
Шлет почасовой тик планировщика (scheduler), только при включенных авто-рассылках и не на паузе, с 10 до 20 по
Мехико. Каждому лиду каждое правило один раз; бот не пишет лиду, если за 20 часов уже что-то ему писал; не пишет
клиентам, «не писать» и чатам, где отвечает человек. Только Telegram.
Текст: абзацы через пустую строку — отдельные сообщения; [nombre] — имя; работают и [event_date], [event_link] и
прочие подстановки бота (sender.render_bubbles).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import db
import escalation
import funnel
import interes
import sender
import tg_channel

logger = logging.getLogger("matchmatch.seguimientos")

KEY = "custom_followups"
INTERESTS = ("any", "event", "agency")
TRIGGERS = ("silence", "stage")
MAX_MEDIA = 3
MAX_TEXT = 1500
MAX_DAYS = 365
WINDOW_DAYS = 14               # порог пересечен за последние 2 недели: новое правило не будит давно молчащих
BATCH = 50                     # за тик на правило
HOUR_FROM, HOUR_TO = 10, 20    # как остальные фоллоу апы
CDMX = ZoneInfo("America/Mexico_City")
_LOCK = asyncio.Lock()         # правка списка целиком: две правки разом не теряются


# не подошел (возраст, не холост, эскорт…): бот молчит всегда, такой этап выбрать нельзя
NEVER_STAGE = "rejected"
# без выбранного этапа не пишем тем, кого бот и так не догоняет (клиент, купил билет, не купил, лист ожидания,
# не подошел) и записанным на звонок; выбрать их можно явно (например «не купил билет → фото»), кроме NEVER_STAGE
DEFAULT_EXCLUDE = sorted(set(funnel.NO_FOLLOWUP_STAGES) | {"videocall_set", NEVER_STAGE})


class Invalid(ValueError):
    pass


def _storage_prefix() -> str:
    """Фото и видео — только из нашего хранилища (загрузка во вкладке), чужие ссылки лидам не шлем."""
    from config import settings
    return f"{(settings.supabase_url or '').rstrip('/')}/storage/v1/object/public/"


async def get_rules() -> list[dict]:
    raw = await db.get_setting(KEY)
    try:
        rules = json.loads(raw) if raw else []
    except ValueError:
        logger.error("custom_followups: не JSON в app_settings")
        rules = []
    return [r for r in rules if isinstance(r, dict) and r.get("id")]


async def _save(rules: list[dict]) -> None:
    await db.set_setting(KEY, json.dumps(rules, ensure_ascii=False))


def clean(body: dict) -> dict:
    """Проверить и привести поля правила. Ошибка — Invalid с понятным текстом."""
    name = (body.get("name") or "").strip()[:80]
    text = re.sub(r"\n[ \t]*\n", "\n\n", (body.get("text") or "").replace("\r\n", "\n").strip())
    if not text:
        raise Invalid("text required")
    if len(text) > MAX_TEXT:
        raise Invalid(f"text: max {MAX_TEXT} characters")
    interest = body.get("interest") or "any"
    if interest not in INTERESTS:
        raise Invalid("interest: any | event | agency")
    trigger = body.get("trigger") or "silence"
    if trigger not in TRIGGERS:
        raise Invalid("trigger: silence | stage")
    try:
        days = int(body.get("days"))
    except (TypeError, ValueError):
        raise Invalid("days: number") from None
    if not 1 <= days <= MAX_DAYS:
        raise Invalid(f"days: 1..{MAX_DAYS}")
    stages = [s for s in (body.get("stages") or []) if isinstance(s, str)]
    bad = [s for s in stages if s not in funnel.FUNNEL_STAGES]
    if bad:
        raise Invalid(f"unknown stage: {bad[0]}")
    if NEVER_STAGE in stages:
        raise Invalid("stage rejected: the bot never writes to people who did not fit")
    if trigger == "stage" and not stages:
        raise Invalid("stage trigger needs at least one stage")
    media = [m for m in (body.get("media") or []) if isinstance(m, str) and m.startswith(_storage_prefix())]
    if len(media) > MAX_MEDIA:
        raise Invalid(f"media: max {MAX_MEDIA}")
    return {"name": name or text[:40], "text": text, "interest": interest, "trigger": trigger, "days": days,
            "stages": stages, "media": media, "enabled": bool(body.get("enabled", False))}


async def create(body: dict, by: str | None) -> dict:
    rule = {"id": uuid.uuid4().hex[:10], **clean(body), "createdBy": by,
            "createdAt": datetime.now(timezone.utc).isoformat()}
    async with _LOCK:
        rules = await get_rules()
        rules.append(rule)
        await _save(rules)
    return rule


async def update(rule_id: str, body: dict, by: str | None) -> dict | None:
    async with _LOCK:
        rules = await get_rules()
        for i, r in enumerate(rules):
            if r["id"] == rule_id:
                merged = {**r, **{k: v for k, v in body.items() if v is not None}}
                rules[i] = {**r, **clean(merged), "updatedBy": by,
                            "updatedAt": datetime.now(timezone.utc).isoformat()}
                await _save(rules)
                return rules[i]
    return None


async def delete(rule_id: str) -> bool:
    async with _LOCK:
        rules = await get_rules()
        left = [r for r in rules if r["id"] != rule_id]
        if len(left) == len(rules):
            return False
        await _save(left)
    return True


async def count_now(rule: dict) -> int:
    """Скольким людям правило ушло бы прямо сейчас (без учета окна 10-20)."""
    return await db.cfu_candidates(rule["id"], rule["interest"], rule["stages"], rule["trigger"], rule["days"],
                                   WINDOW_DAYS, count_only=True, exclude=DEFAULT_EXCLUDE)


def personalize(text: str, name: str | None) -> list[str]:
    """[nombre] → имя; без имени убираем аккуратно («Hola [nombre]!» → «Hola!»). Абзацы — отдельные сообщения."""
    n = (name or "").strip().split(" ")[0] if (name or "").strip() else ""
    out = text.replace("[nombre]", n) if n else re.sub(r"\s*\[nombre\]", "", text)
    return [p.strip() for p in out.split("\n\n") if p.strip()]


async def _send_media(phone: str, url: str) -> bool:
    ok = await sender._send_content_uri(phone, url, "seguimiento", sender.compute_media_delay())
    if ok:
        await db.save_outbound(phone, "[фото/видео фоллоу апа]")
    return ok


async def send_to_lead(lead: dict, rule: dict) -> bool:
    """Текст, потом фото. Отметку ставим, если ушел текст (иначе повтор на следующем тике)."""
    phone = lead["phone"]
    # отметка ДО отправки (ревью 2026-12-02): не ушло (лид заблокировал бота, ответил в этот момент, чат забрал
    # человек) — не пытаемся каждый час; ушло, а отметка не записалась — не шлем второй раз
    await db.cfu_mark(phone, rule["id"])
    sent = await sender.send(phone, personalize(rule["text"], lead.get("name") or lead.get("whatsapp_name")))
    if not sent:
        logger.warning("seguimiento %s: текст лиду %s не ушел, больше не пробуем", rule["id"], phone)
        return False
    for url in rule.get("media") or []:
        if not await _send_media(phone, url):
            logger.warning("seguimiento %s: фото лиду %s не ушло", rule["id"], phone)
    return True


async def send_test(rule: dict, tg_id: int, name: str | None) -> None:
    """Пробная отправка в свой чат с ботом для лидов (только тестеры: им бот пишет). В базу не пишем."""
    phone = f"tg_{tg_id}"
    for b in await sender.render_bubbles(personalize(rule["text"], name), phone):
        await tg_channel.send_text(phone, b)
    for url in rule.get("media") or []:
        await tg_channel.send_media(phone, url)


def _window_open(now: datetime) -> bool:
    return HOUR_FROM <= now.astimezone(CDMX).hour < HOUR_TO


async def _dia_de_recordatorio(now: datetime) -> bool:
    """Сегодня T-1 или день ивента (interes.dia_de_recordatorio). Настройки не прочитались — считаем, что да."""
    try:
        s = await db.get_settings(["event_active", "event_date"])
    except Exception:
        logger.exception("seguimientos: настройки ивента не прочитались — аудиторию ивента сегодня пропускаю")
        return True
    return interes.dia_de_recordatorio(s, now.astimezone(CDMX).date())


async def run(now: datetime | None = None) -> int:
    """Шаг планировщика: разослать включенные свои фоллоу апы. Вернуть, сколько ушло.

    За день до ивента и в день ивента аудитории ивента (selected_service='event') не шлем — ей уходит напоминание
    об ивенте, одно сообщение вместо двух (как догоны и «после звонка», 2026-12-11). Отметку не ставим: правило уйдет
    ему после ивента, если еще подходит."""
    now = now or datetime.now(timezone.utc)
    if not _window_open(now):
        return 0
    dia_evento = await _dia_de_recordatorio(now)
    done = 0
    touched: set[str] = set()                 # одному лиду за тик не больше одного своего фоллоу апа
    for rule in [r for r in await get_rules() if r.get("enabled")]:
        try:
            leads = await db.cfu_candidates(rule["id"], rule["interest"], rule["stages"], rule["trigger"],
                                            rule["days"], WINDOW_DAYS, limit=BATCH, exclude=DEFAULT_EXCLUDE)
        except Exception as e:
            logger.exception("seguimiento %s: подбор упал", rule.get("id"))
            await escalation.notify_error("seguimientos.candidates", repr(e))
            continue
        for lead in leads:
            if lead["phone"] in touched:
                continue
            if dia_evento and lead.get("selected_service") == "event":
                continue
            try:
                if await send_to_lead(lead, rule):
                    touched.add(lead["phone"])
                    done += 1
            except Exception as e:
                logger.exception("seguimiento %s: отправка %s упала", rule.get("id"), lead["phone"])
                await escalation.notify_error("seguimientos.send", repr(e), lead["phone"])
    if done:
        logger.info("seguimientos: ушло %d", done)
    return done
