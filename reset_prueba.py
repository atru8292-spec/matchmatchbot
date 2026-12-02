"""Сброс тестового чата «с чистого листа» (2026-12-02: «сделай удобно Рите сбрасывать историю, понятно где-то»).

Два входа, одна логика:
- в самом боте для лидов: тестер (TG_LEAD_TESTERS) пишет /reset (команда в меню бота видна только тестерам),
  бот переспрашивает кнопками «🗑 Да, стереть» / «Отмена»;
- в CRM: кнопка «Сбросить тест» в карточке тестового лида (и ↺ в «Тестовых номерах»).

Сбрасываются только тестовые номера (db.bypass_phone_set: SILENT_BYPASS_PHONES, тестеры Telegram, «Тестовые
номера» CRM). Настоящего лида сбросить нельзя: проверка здесь, а не только в интерфейсе.
Что стирается: строка лида и все, что на нее ссылается (ON DELETE CASCADE: сообщения, фото, стадии, заметки,
созвоны, задачи, сделки, оплаты), плюс событие брони в Google Calendar.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

import booking
import db
import escalation
import gcal
import tg_channel
from config import settings
from phones import canonical_phone

logger = logging.getLogger("matchmatch.reset_prueba")

RESET_CMD_RE = re.compile(r"^/reset(?:@\w+)?\s*$", re.IGNORECASE)
CONFIRM = "🗑 Да, стереть"
CANCEL = "Отмена"
ASK = ("Стереть всю историю этого теста? Удалятся переписка, анкета, фото, сделки и звонок в календаре, "
       "и бот начнет с тобой заново.")
DONE = ("Готово, история стерта. Напиши что-нибудь, и бот начнет как с новым человеком.\n\n"
        "Старые сообщения на экране можно убрать самой: в чате ⋯, потом «Очистить историю».")
KEPT = "Ок, ничего не стерла."
FAILED = "Не получилось стереть, Арина уже знает. Попробуй еще раз чуть позже."
# команда в меню бота (только в чатах тестеров, BotCommandScopeChat)
MENU = [{"command": "reset", "description": "Начать тест заново"}]

_CONFIRM_KB = {"keyboard": [[{"text": CONFIRM}], [{"text": CANCEL}]],
               "resize_keyboard": True, "one_time_keyboard": True}
_NO_KB = {"remove_keyboard": True}
_PENDING_TTL = 600.0               # «Да, стереть» принимаем 10 минут после /reset
_pending: dict[str, float] = {}    # phone → когда тестер нажал /reset (процесс один)


class NotATestLead(Exception):
    """Номер не тестовый — сбрасывать нельзя."""


async def is_test_phone(phone: str | None) -> bool:
    """Тестовый номер: ENV-тестеры, тестеры Telegram или «Тестовые номера» CRM."""
    key = canonical_phone(phone or "")
    return bool(key) and key in await db.bypass_phone_set()


def _burst_lock(phone: str) -> asyncio.Lock:
    """Та же блокировка, под которой main разбирает залп этого лида: сброс ждет, пока бот договорит,
    иначе ответ уйдет уже после «Готово» и запишется в удаленного лида (ревью 2026-12-02)."""
    import main                       # реестр блокировок залпов живет в main (там же ключ с циклом событий)
    return main._burst_locks.setdefault((id(asyncio.get_running_loop()), phone), asyncio.Lock())


async def reset(phone: str, actor: str) -> dict:
    """Стереть тестового лида целиком. Не тестовый → NotATestLead. Сбой базы — исключение (вызывающий алертит).
    Сбой календаря не мешает сбросу: техалерт, событие удалит человек."""
    if not await is_test_phone(phone):
        raise NotATestLead(phone)
    lead = await db.get_lead_by_phone(db._wa_phone(phone))
    # удаляем ту строку, что нашлась (мексиканский номер мог лечь как wa_52… при сбросе по wa_521…)
    key = (lead or {}).get("phone") or db._wa_phone(phone)
    async with _burst_lock(key):
        evento = None
        event_id = (lead or {}).get("videocall_event_id")
        if event_id:
            try:
                # проверка «тестовый» уже выше (с «Тестовыми номерами» CRM), поэтому напрямую, а не borrar_evento_de_prueba
                await gcal.cancel_event(event_id, booking.calendario_de(lead))
                evento = event_id
            except Exception as e:
                logger.exception("reset_prueba: событие в календаре не удалилось [%s]", key)
                await escalation.notify_error("reset_prueba.calendar", repr(e), key)
        deleted = await db.reset_lead_history(key)
    _pending.pop(key, None)
    _pending.pop(db._wa_phone(phone), None)
    try:
        await db.log_manager_action(key, "test_number_reset", actor,
                                    {"had_history": deleted, "calendar_event_deleted": evento})
    except Exception:
        logger.exception("reset_prueba: действие не записано в журнал [%s]", key)
    logger.info("reset_prueba: %s сброшен (%s), лид был: %s, событие: %s", key, actor, deleted, evento)
    return {"hadHistory": deleted, "calendarEventDeleted": evento}


def _text_of(update: dict) -> str:
    msg = update.get("message") if isinstance(update, dict) else None
    text = msg.get("text") if isinstance(msg, dict) else None
    return text.strip() if isinstance(text, str) else ""


async def handle_tg(update: dict, uid: int) -> bool:
    """/reset в боте для лидов. True — сообщение служебное, обработано здесь (боту и в базу не идет)."""
    phone = f"tg_{uid}"
    if phone not in settings.tg_lead_tester_keys:
        return False
    text = _text_of(update)
    now = time.monotonic()
    if RESET_CMD_RE.match(text):
        _pending[phone] = now
        await tg_channel.send_text(phone, ASK, _CONFIRM_KB)
        return True
    asked = _pending.get(phone)
    if asked is None or now - asked > _PENDING_TTL:
        _pending.pop(phone, None)
        return False
    if text == CANCEL:
        _pending.pop(phone, None)
        await tg_channel.send_text(phone, KEPT, _NO_KB)
        return True
    if text != CONFIRM:
        return False
    _pending.pop(phone, None)
    task = asyncio.create_task(_reset_from_bot(phone, uid))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


_tasks: set[asyncio.Task] = set()     # фоновые сбросы из бота (ссылки, чтобы их не собрал GC)


async def _reset_from_bot(phone: str, uid: int) -> None:
    """Сброс по «🗑 Да, стереть»: фоном, потому что ждет, пока бот договорит текущий ответ."""
    try:
        await reset(phone, f"tg:{uid}")
    except Exception as e:
        logger.exception("reset_prueba: сброс из бота упал [%s]", phone)
        await escalation.notify_error("reset_prueba.handle_tg", repr(e), phone)
        await _say(phone, FAILED)
        return
    await _say(phone, DONE)


async def _say(phone: str, text: str) -> None:
    try:
        await tg_channel.send_text(phone, text, _NO_KB)
    except Exception:
        logger.exception("reset_prueba: ответ тестеру не ушел [%s]", phone)


async def set_tester_menu() -> None:
    """Команда /reset в меню бота — только в чатах тестеров. Сбой не критичен: лог (команда все равно работает)."""
    if not settings.tg_lead_bot_token:
        return
    for key in sorted(settings.tg_lead_tester_keys):
        try:
            await tg_channel._call("setMyCommands", {
                "commands": MENU, "scope": {"type": "chat", "chat_id": int(tg_channel.chat_id_of(key))}})
        except Exception:
            logger.warning("reset_prueba: меню /reset не поставилось для %s", key, exc_info=True)
