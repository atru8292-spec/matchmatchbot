"""«Как прошел созвон?» в Telegram после звонка (Рита 2026-12-02: «после звонка чтобы ей приходило поставить
напоминалку, через два дня фоллоу ап, чтобы в задачах было… или возможность самой»).

Через час после начала звонка тому, кто его вел (иначе кто ведет лида), бот «Лиды» пишет в личку:
«Как прошел созвон с Хуаном?» и кнопки итога. Нажала — итог записан как в CRM (crm_calls_api.record_outcome:
созвон, этап, сделка), задача создана сама (думает → «Узнать, что решил» через 2 дня и т.д.). Дальше кнопками:
срок задачи, свой текст, без задачи, сменить этап, открыть в CRM. Итог уже отметили в CRM — не спрашиваем.
Язык — как переключатель RU/EN в CRM у этого человека (app_settings team_lang:<tg_id>).

callback_data: pc:<действие>:<аргумент>:<ключ лида> (до 64 байт).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

import crm_auth
import db
import escalation
import funnel
from config import settings

logger = logging.getLogger("matchmatch.post_call")

CDMX = ZoneInfo("America/Mexico_City")
CB = "pc"
ASK_AFTER = timedelta(minutes=60)      # от начала звонка: агентство 45 минут + запас, ивент 30
LOOKBACK = timedelta(hours=12)         # старые звонки не поднимаем
ASKED_KEY = "call_ask:{phone}:{ts}"
LANG_KEY = "team_lang:{tg_id}"
DUE_HOUR = 18                          # срок задачи — 18:00 по Мехико, как в CRM

# короткие коды итогов в кнопках (место в callback_data)
OUT = {"b": "bought", "t": "thinking", "n": "not_bought", "x": "no_show", "r": "rescheduled"}
SHORT = {v: k for k, v in OUT.items()}
# задача по итогу: ключ текста и через сколько дней. Купил — без задачи (как в CRM), кнопками можно добавить
TASK = {"thinking": ("task_thinking", 2), "not_bought": ("task_not_bought", 7), "no_show": ("task_no_show", 1),
        "rescheduled": ("task_rescheduled", 1), "bought": ("task_bought", 1)}
AUTO_TASK = ("thinking", "not_bought", "no_show", "rescheduled")
DAYS = (1, 2, 3, 7)
# этапы, которые меняют руками (без «Новый»: его ставит бот)
STAGES = ("qualifying", "photo_pending", "qualified", "pitched", "videocall_set", "client_agency",
          "event_attended", "lost", "rejected", "nurture")

T = {
    "ru": {
        "ask": "📞 Как прошел созвон с {name} ({time})?",
        "bought": "Купил", "thinking": "Думает", "not_bought": "Не купил", "no_show": "Не пришел",
        "rescheduled": "Перенесли",
        "done": "✅ {name}: {outcome}.",
        "task": "Задача: {title}, {date}.", "no_task": "Без задачи.",
        "pay": "Сумму и оплату внеси в CRM.",
        "task_thinking": "Узнать, что решил", "task_not_bought": "Предложить ивент",
        "task_no_show": "Связаться и перенести созвон", "task_rescheduled": "Назначить новую дату созвона",
        "task_bought": "Отправить договор и детали",
        "d1": "Завтра", "d2": "Через 2 дня", "d3": "Через 3 дня", "d7": "Через неделю",
        "own": "✏️ Свой текст", "drop": "Без задачи", "stage": "Сменить этап", "crm": "🗂 Открыть в CRM",
        "write": "Напиши текст задачи для {name} одним сообщением.",
        "stage_ask": "Какой этап у {name}?", "stage_done": "Этап у {name}: {label}.",
        "gone": "Этого лида уже нет в CRM.", "error": "⚠️ Не получилось, попробуй в CRM.",
    },
    "en": {
        "ask": "📞 How did the call with {name} go ({time})?",
        "bought": "Bought", "thinking": "Thinking", "not_bought": "Didn't buy", "no_show": "No-show",
        "rescheduled": "Rescheduled",
        "done": "✅ {name}: {outcome}.",
        "task": "Task: {title}, {date}.", "no_task": "No task.",
        "pay": "Add the amount and payment in the CRM.",
        "task_thinking": "Ask what he decided", "task_not_bought": "Offer the event",
        "task_no_show": "Get in touch and reschedule the call", "task_rescheduled": "Set a new call date",
        "task_bought": "Send the contract and details",
        "d1": "Tomorrow", "d2": "In 2 days", "d3": "In 3 days", "d7": "In a week",
        "own": "✏️ Own text", "drop": "No task", "stage": "Change stage", "crm": "🗂 Open in CRM",
        "write": "Write the task for {name} in one message.",
        "stage_ask": "Which stage is {name} at?", "stage_done": "{name} is now at: {label}.",
        "gone": "This lead is no longer in the CRM.", "error": "⚠️ That didn't work, try in the CRM.",
    },
}
STAGE_EN = {"new": "New", "qualifying": "Talking", "photo_pending": "Waiting for photo", "qualified": "Good fit",
            "pitched": "Knows the price", "videocall_set": "Call booked", "client_agency": "Agency client",
            "event_attended": "Bought a ticket", "rejected": "Not a fit", "lost": "Didn't buy",
            "nurture": "Waiting list"}
_MONTHS_RU = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")

# «Свой текст»: ждем следующее сообщение этого человека (процесс один). tg_id → (ключ лида, id задачи, итог, срок)
_WAIT_TTL = 15 * 60
_waiting: dict[int, tuple[str, int, str, float]] = {}
# итог по этому сообщению уже записан: двойной тап не создает вторую задачу и второй созвон (ревью 2026-12-02)
_done_msgs: dict[tuple[str, int], float] = {}
_DONE_TTL = 24 * 3600


# ===== язык и форматирование =====

async def lang_of(tg_id: int | None) -> str:
    """Язык человека из команды: как переключатель в CRM. Сбой или не задан — русский."""
    if not tg_id:
        return "ru"
    try:
        return "en" if await db.get_setting(LANG_KEY.format(tg_id=tg_id)) == "en" else "ru"
    except Exception:
        logger.warning("post_call: язык не прочитался для %s", tg_id, exc_info=True)
        return "ru"


async def save_lang(tg_id: int, lang: str) -> None:
    await db.set_setting(LANG_KEY.format(tg_id=tg_id), "en" if lang == "en" else "ru")


def _date(d: datetime | None, lang: str) -> str:
    if not d:
        return ""
    loc = d.astimezone(CDMX)
    return f"{loc.day} {_MONTHS_RU[loc.month - 1]}" if lang == "ru" else loc.strftime("%b ") + str(loc.day)


def _hhmm(d: datetime) -> str:
    return d.astimezone(CDMX).strftime("%H:%M")


def due_in(days: int, now: datetime | None = None) -> datetime:
    """Через N дней в 18:00 по Мехико (как «срок» в CRM)."""
    today = (now or datetime.now(timezone.utc)).astimezone(CDMX).date()
    return datetime.combine(today + timedelta(days=days), datetime.min.time(), CDMX).replace(hour=DUE_HOUR)


def _stage_label(code: str, lang: str) -> str:
    return STAGE_EN.get(code, code) if lang == "en" else funnel.stage_label(code)


def _cb(action: str, arg: str, phone: str) -> str:
    return f"{CB}:{action}:{arg}:{phone}"


def _ask_kb(phone: str, lang: str) -> dict:
    t = T[lang]
    b = lambda o: {"text": t[o], "callback_data": _cb("o", SHORT[o], phone)}   # noqa: E731
    return {"inline_keyboard": [[b("bought"), b("thinking")], [b("not_bought"), b("no_show")], [b("rescheduled")],
                                [{"text": t["crm"], "url": escalation.crm_link(phone)}]]}


def _after_kb(phone: str, task_id: int, outcome: str, lang: str) -> dict:
    t = T[lang]
    oc = SHORT[outcome]
    days = [{"text": t[f"d{d}"], "callback_data": _cb("d", f"{d}.{task_id}.{oc}", phone)} for d in DAYS]
    rows = [days[:2], days[2:], [{"text": t["own"], "callback_data": _cb("w", f"{task_id}.{oc}", phone)}]]
    if task_id:
        rows[-1].append({"text": t["drop"], "callback_data": _cb("x", f"{task_id}.{oc}", phone)})
    rows += [[{"text": t["stage"], "callback_data": _cb("s", "m", phone)}],
             [{"text": t["crm"], "url": escalation.crm_link(phone)}]]
    return {"inline_keyboard": rows}


def _summary(name: str, outcome: str, task: dict | None, lang: str) -> str:
    t = T[lang]
    lines = [t["done"].format(name=name, outcome=t[outcome].lower())]
    lines.append(t["task"].format(title=task["title"], date=_date(task.get("due_at"), lang)) if task else t["no_task"])
    if outcome == "bought":
        lines.append(t["pay"])
    return "\n".join(lines)


def _name(lead: dict | None) -> str:
    return ((lead or {}).get("name") or (lead or {}).get("whatsapp_name") or "лид").strip()


async def _edit(chat_id, message_id, text: str, kb: dict | None) -> None:
    """Заменить текст и кнопки сообщения. Не вышло (старое, удалено) — новым сообщением."""
    token = settings.tg_manager_bot_token
    if token and message_id:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.post(f"https://api.telegram.org/bot{token}/editMessageText",
                                      json={"chat_id": str(chat_id), "message_id": message_id, "text": text,
                                            "disable_web_page_preview": True, **({"reply_markup": kb} if kb else {})})
            if r.status_code == 200:
                return
            logger.warning("post_call: editMessageText вернул %s", r.status_code)
        except Exception:
            logger.warning("post_call: editMessageText не прошел", exc_info=True)
    await escalation._send_telegram(token, str(chat_id), text, kb)


# ===== вопрос после созвона (шаг планировщика) =====

def _recipient(call: dict) -> crm_auth.CrmUser | None:
    """Кто вел звонок, иначе кто ведет лида (только люди из команды с Telegram)."""
    by_name = {u.name: u for u in crm_auth.USERS.values()}
    for name in (call.get("assignee"), call.get("owner")):
        if name in by_name:
            return by_name[name]
    return None


async def run(now: datetime | None = None) -> int:
    """Спросить «Как прошел созвон?» про звонки, начавшиеся 1-12 часов назад, без итога. Вернуть, сколько ушло."""
    now = now or datetime.now(timezone.utc)
    sent = 0
    for call in await db.calls_to_ask(now - LOOKBACK, now - ASK_AFTER):
        phone, at = call["phone"], call["videocall_at"]
        try:
            who = _recipient(call)
            if who is None:
                logger.info("post_call: у звонка %s нет ответственного — не спрашиваю", phone)
                continue
            if await db.has_call_outcome_near(phone, at):
                continue                                       # итог уже отметили в CRM
            key = ASKED_KEY.format(phone=phone, ts=int(at.timestamp()))
            if not await db.claim_setting(key, "1"):
                continue                                       # уже спрашивали
            lang = await lang_of(who.tg_id)
            text = T[lang]["ask"].format(name=_name(call), time=_hhmm(at))
            if await escalation._send_telegram(settings.tg_manager_bot_token, str(who.tg_id), text,
                                               _ask_kb(phone, lang)):
                sent += 1
            else:
                await db.set_setting(key, "0")                 # не дошло (не нажала Start) — спросим на следующем шаге
        except Exception as e:
            logger.exception("post_call: вопрос про созвон %s не ушел", phone)
            await escalation.notify_error("post_call.run", repr(e), phone)
    return sent


# ===== кнопки =====

def _team_name(tg_id) -> str | None:
    for u in crm_auth.USERS.values():
        if str(u.tg_id) == str(tg_id):
            return u.name
    return None


async def _new_task(lead: dict, outcome: str, days: int, by: str | None, lang: str,
                    title: str | None = None) -> dict:
    import crm_calls_api
    key, _ = TASK[outcome]
    return await db.create_lead_task(lead["phone"], title or T[lang][key], due_at=due_in(days),
                                     assignee=crm_calls_api._follow_up_assignee(lead, None) or by,
                                     source="call", created_by=by)


async def handle_callback(chat_id, message_id, frm: dict, data: str, actor: str) -> str:
    """Кнопка из сообщения «Как прошел созвон?». Вернуть короткий текст для answerCallbackQuery."""
    import crm_calls_api
    import crm_leads_api
    try:
        _, action, arg, phone = data.split(":", 3)
    except ValueError:
        return "?"
    tg_id = frm.get("id")
    lang = await lang_of(tg_id)
    t = T[lang]
    by = _team_name(tg_id)
    lead = await db.get_lead_by_phone(phone)
    if not lead:
        await _edit(chat_id, message_id, t["gone"], None)
        return ""
    name = _name(lead)
    if action == "o":                                          # итог
        outcome = OUT.get(arg)
        if not outcome:
            return "?"
        key = (str(chat_id), int(message_id or 0))
        now = time.monotonic()
        for k in [k for k, at in _done_msgs.items() if now - at > _DONE_TTL]:
            _done_msgs.pop(k, None)
        if message_id and key in _done_msgs:
            return t[outcome]                                  # уже записано этим же сообщением
        if message_id:
            _done_msgs[key] = now
        await crm_calls_api.record_outcome(lead, outcome, by=by, actor=actor)
        task = None
        if outcome in AUTO_TASK:
            try:
                task = await _new_task(lead, outcome, TASK[outcome][1], by, lang)
            except Exception as e:
                logger.exception("post_call: задача не создалась [%s]", phone)
                await escalation.notify_error("post_call.task", repr(e), phone)
        await _edit(chat_id, message_id, _summary(name, outcome, task, lang),
                    _after_kb(phone, task["id"] if task else 0, outcome, lang))
        return t[outcome]
    if action in ("d", "x", "w"):                              # срок / без задачи / свой текст
        parts = arg.split(".")
        if action == "d":
            days, task_id, outcome = int(parts[0]), int(parts[1]), OUT.get(parts[2], "thinking")
        else:
            days, task_id, outcome = TASK[OUT.get(parts[1], "thinking")][1], int(parts[0]), OUT.get(parts[1], "thinking")
        if action == "w":
            _waiting[int(tg_id)] = (phone, task_id, outcome, time.monotonic())
            await escalation._send_telegram(settings.tg_manager_bot_token, str(chat_id),
                                            t["write"].format(name=name))
            return ""
        if action == "x":
            if task_id:
                await db.delete_task(task_id)
            await _edit(chat_id, message_id, _summary(name, outcome, None, lang), _after_kb(phone, 0, outcome, lang))
            return t["drop"]
        task = await db.update_task(task_id, due_at=due_in(days)) if task_id else None
        if task is None:
            task = await _new_task(lead, outcome, days, by, lang)
        await _edit(chat_id, message_id, _summary(name, outcome, task, lang), _after_kb(phone, task["id"], outcome, lang))
        return t[f"d{days}"] if f"d{days}" in t else ""
    if action == "s":                                          # этап
        if arg == "m":
            rows = [[{"text": _stage_label(s, lang), "callback_data": _cb("s", s, phone)}] for s in STAGES]
            await escalation._send_telegram(settings.tg_manager_bot_token, str(chat_id),
                                            t["stage_ask"].format(name=name), {"inline_keyboard": rows})
            return ""
        if arg not in funnel.FUNNEL_STAGES:
            return "?"
        await crm_leads_api.change_stage(lead, arg, actor=actor, by=by, source="telegram")
        await _edit(chat_id, message_id, t["stage_done"].format(name=name, label=_stage_label(arg, lang)), None)
        return _stage_label(arg, lang)
    return "?"


async def on_text(chat_id, tg_id, text: str) -> bool:
    """Текст после «✏️ Свой текст» — это задача. True — обработали (дальше не помощь бота)."""
    wait = _waiting.get(int(tg_id or 0))
    if not wait or not text or text.startswith("/"):
        return False
    phone, task_id, outcome, at = wait
    if time.monotonic() - at > _WAIT_TTL:
        _waiting.pop(int(tg_id), None)
        return False
    _waiting.pop(int(tg_id), None)
    lang = await lang_of(tg_id)
    t = T[lang]
    title = text.strip()[:300]
    try:
        lead = await db.get_lead_by_phone(phone)
        if not lead:
            await escalation._send_telegram(settings.tg_manager_bot_token, str(chat_id), t["gone"])
            return True
        task = await db.update_task(task_id, title=title) if task_id else None
        if task is None:
            task = await _new_task(lead, outcome, TASK[outcome][1], _team_name(tg_id), lang, title=title)
    except Exception as e:
        logger.exception("post_call: свой текст задачи не сохранился [%s]", phone)
        await escalation.notify_error("post_call.on_text", repr(e), phone)
        await escalation._send_telegram(settings.tg_manager_bot_token, str(chat_id), t["error"])
        return True
    await escalation._send_telegram(settings.tg_manager_bot_token, str(chat_id),
                                    _summary(_name(lead), outcome, task, lang),
                                    _after_kb(phone, task["id"], outcome, lang))
    return True
