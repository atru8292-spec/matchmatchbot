"""Менеджер-бот (блок 11): приём команд и кнопок из Telegram (бот «Лиды»).

Аня и разработка управляют ботом прямо из Telegram, не заходя в БД:
  /leads, /lead, /takeover, /release, /block, /whitelist_add/remove/list
плюс inline-кнопки под алертами эскалации (общаться лично / больше не отвечать / решение по фото).

Транспорт — Telegram webhook: эндпоинт в main.py принимает update и зовёт handle_update.
Команды доступны только authorized user_id (config.manager_admin_ids). Модуль НИКОГДА
не роняет вебхук: любой сбой ловим, логируем, по возможности отвечаем текстом об ошибке.

Импортирует db и escalation (одностороннее — escalation про manager_bot не знает).
Фото-действия (одобрить/другое/больше не отвечать) переиспользуют main._run_ai/_send_scenario
через ленивый импорт внутри функции (main грузит manager_bot для эндпоинта — избегаем цикла).
"""
from __future__ import annotations

import contextvars
import logging
import time

import httpx

import actions
import db
import escalation
import funnel
import sender
from config import settings

logger = logging.getLogger("matchmatch.manager_bot")

HELP_TEXT = (
    "👋 Привет! Я помогаю вести переписку с новыми людьми.\n\n"
    "🗂 /crm — открыть панель CRM (мини-апп)\n\n"
    "Активные лиды:\n"
    "📋 /leads — список активных\n"
    "📇 /lead и номер — карточка лида (переписка, статус)\n\n"
    "Переписка:\n"
    "✋ /takeover и номер — вести переписку вручную (бот замолкает)\n"
    "🤖 /release и номер — вернуть боту (бот снова отвечает)\n"
    "🔕 /stop и номер — перестать отвечать человеку\n\n"
    "Клиенты из списка (бот им не пишет):\n"
    "⭐ /client_add и номер — отметить клиента\n"
    "➖ /client_remove и номер — убрать из клиентов\n"
    "📃 /clients — список клиентов\n\n"
    "Ивент:\n"
    "🎟 /event — настройки ивента и ссылок\n"
    "📅 /set_event дата время | адрес — задать ивент\n"
    "💳 /set_event_link url — ссылка оплаты/брони\n"
    "🖼 /set_invitation url — картинка-приглашение (+ /invitation_on)\n"
    "📚 /set_course_link url — ссылка на курсы\n\n"
    "Управление ботом (кнопки внизу экрана):\n"
    "⏸ /stop_bot — остановить бота (сразу)\n"
    "▶️ /start_bot — включить бота (с подтверждением)\n"
    "📊 /status — статус бота\n\n"
    "💡 Проще всего — жать кнопки под сообщениями."
)

# ===== Управление ботом: пауза / включение / статус =====
BTN_STOP = "⏸ Остановить бота"
BTN_START = "▶️ Включить бота"
BTN_STATUS = "📊 Статус"
# Включение из Telegram открывает владелица в день запуска (app_settings, ставит руками).
TG_RESUME_KEY = "tg_resume_enabled"
RESUME_CONFIRM_TTL_SEC = 600  # «Да, включить» действует 10 минут
CB_BOT = "bot"  # callback_data 'bot:resume_yes' / 'bot:resume_no' (не путать с escalation.CB)

STOP_TEXT = ("⏸ Бот остановлен. Сейчас лидам отвечаешь только ты. "
             "Новые сообщения сохраняются, ничего не теряется.")
RESUME_CLOSED_TEXT = "Включение бота из Телеграма пока закрыто. Напиши Арине."


# ===== Утилиты =====

def _digits(phone: str) -> str:
    """Читаемый номер для вывода: срезаем префикс wa_."""
    return (phone or "").replace("wa_", "", 1)


def _norm_phone(raw: str) -> str | None:
    """Нормализовать телефон в 'wa_<digits>' или None (если цифр нет — сообщим об ошибке)."""
    try:
        return db._wa_phone(raw)
    except ValueError:
        return None


def is_admin(user_id) -> bool:
    """Разрешён ли Telegram user_id управлять ботом."""
    try:
        return int(user_id) in settings.manager_admin_ids
    except (TypeError, ValueError):
        return False


def _actor(frm: dict) -> str:
    """Кто выполнил действие — для added_by в whitelist / логов."""
    if not frm:
        return "tg:?"
    uname = frm.get("username")
    if uname:
        return f"@{uname}"
    name = frm.get("first_name") or ""
    return f"{name} (tg:{frm.get('id')})".strip()


# Кто нажал кнопку (callback from.id): всплывающий ответ на кнопке — на его языке CRM (2026-12-10)
_quien: contextvars.ContextVar = contextvars.ContextVar("manager_bot_quien", default=None)


async def _para(chat_id, text: str, reply_markup: dict | None) -> tuple[str, dict | None]:
    """Текст и кнопки для получателя: у кого в CRM EN — по-английски (словарь textos_en/manager_bot, без ИИ),
    остальным и группам — как есть. Не бросает (escalation._for_chat ловит сбои и отдает исходное)."""
    if reply_markup and "keyboard" in reply_markup:
        # нижние кнопки (reply keyboard): подписи переводим так же, как inline-кнопки
        t, kb = await escalation._for_chat(chat_id, text, {"inline_keyboard": reply_markup["keyboard"]})
        return t, {**reply_markup, "keyboard": (kb or {}).get("inline_keyboard") or reply_markup["keyboard"]}
    return await escalation._for_chat(chat_id, text, reply_markup)


async def _reply(chat_id, text: str, reply_markup: dict | None = None) -> None:
    """Ответить в исходный чат ботом «Лиды» (не обязательно чат Ани). EN в CRM — по-английски."""
    text, reply_markup = await _para(chat_id, text, reply_markup)
    await escalation._send_telegram(
        settings.tg_manager_bot_token, str(chat_id), text, reply_markup
    )


def _access_request_kb() -> dict | None:
    """Кнопка «Написать для доступа» → t.me/<support_contact>. None если контакт не задан."""
    handle = (settings.support_contact or "").lstrip("@").strip()
    if not handle:
        return None
    return {"inline_keyboard": [
        [{"text": "✍️ Написать для доступа", "url": f"https://t.me/{handle}"}],
    ]}


def _crm_kb() -> dict:
    """Inline-кнопка запуска мини-CRM (Telegram Web App). Работает в приватном чате."""
    return {"inline_keyboard": [
        [{"text": "🗂 Открыть CRM", "web_app": {"url": settings.mini_app_url}}],
    ]}


async def _cmd_crm(chat_id, args, frm) -> None:
    """Открыть мини-CRM кнопкой (Telegram Web App)."""
    await _reply(chat_id, "Панель MatchMatch CRM — открой кнопкой ниже 👇", _crm_kb())


async def _answer_callback(callback_id: str, text: str = "") -> None:
    """Погасить «часики» на нажатой кнопке (answerCallbackQuery). Токен в логи не пишем."""
    token = settings.tg_manager_bot_token
    if not token:
        return
    if text:
        text, _ = await escalation._for_chat(_quien.get(), text, None)   # язык того, кто нажал
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                json={"callback_query_id": callback_id, "text": text},
            )
            r.raise_for_status()
    except httpx.HTTPStatusError as e:
        logger.error("answerCallbackQuery вернул %s", e.response.status_code)
    except Exception:
        logger.exception("не смог ответить на callback")


async def _send_photo(chat_id, photo_url: str, caption: str | None = None,
                      reply_markup: dict | None = None) -> None:
    """Показать фото в чате (sendPhoto по public URL из Storage). Сбой — лог, не бросает.

    caption — подпись под фото (для карточки-обложки, лимит Telegram 1024 симв.).
    reply_markup — inline-кнопки под фото.
    """
    token = settings.tg_manager_bot_token
    if not token or not photo_url:
        return
    if caption or reply_markup:
        caption, reply_markup = await _para(chat_id, caption or "", reply_markup)
    payload: dict = {"chat_id": str(chat_id), "photo": photo_url}
    if caption:
        payload["caption"] = caption
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(
                f"https://api.telegram.org/bot{token}/sendPhoto", json=payload
            )
            r.raise_for_status()
    except httpx.HTTPStatusError as e:
        logger.error("sendPhoto вернул %s", e.response.status_code)
    except Exception:
        logger.exception("не смог отправить фото")


async def _send_media_group(chat_id, photo_urls: list[str]) -> None:
    """Показать несколько фото ОДНИМ альбомом (Telegram sendMediaGroup) — вместо N
    отдельных сообщений подряд (было раньше, читалось как "одно фото + ещё фото,
    ещё фото..."; прямая просьба владелицы — 2026-08-15).

    Telegram-ограничение: у media group НЕТ inline-кнопок вообще (ни на одном элементе)
    — поэтому текст карточки с кнопками теперь ВСЕГДА уходит отдельным сообщением
    (см. _show_card), сюда фото приходят уже без подписи. Группа — 2-10 элементов;
    больше 10 отправляем несколькими группами. Сбой — лог, не бросает.
    """
    token = settings.tg_manager_bot_token
    if not token or not photo_urls:
        return
    for i in range(0, len(photo_urls), 10):
        chunk = photo_urls[i:i + 10]
        if len(chunk) == 1:  # sendMediaGroup требует 2-10 элементов
            await _send_photo(chat_id, chunk[0])
            continue
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                media = [{"type": "photo", "media": u} for u in chunk]
                r = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMediaGroup",
                    json={"chat_id": str(chat_id), "media": media},
                )
                r.raise_for_status()
        except httpx.HTTPStatusError as e:
            logger.error("sendMediaGroup вернул %s", e.response.status_code)
        except Exception:
            logger.exception("не смог отправить альбом фото")


async def _edit_reply_markup(chat_id, message_id, reply_markup: dict) -> None:
    """Обновить кнопки на уже отправленном сообщении (editMessageReplyMarkup).

    Нужно, чтобы после takeover/release кнопка на карточке сразу менялась
    (Общаться лично ↔ Вернуть боту), без повторного /lead. Сбой — лог, не бросает.
    """
    token = settings.tg_manager_bot_token
    if not token or not message_id:
        return
    # кнопки на алерте, который этот человек получил по-английски, тоже по-английски
    _, reply_markup = await _para(chat_id, "", reply_markup)
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                f"https://api.telegram.org/bot{token}/editMessageReplyMarkup",
                json={"chat_id": str(chat_id), "message_id": message_id,
                      "reply_markup": reply_markup},
            )
            r.raise_for_status()
    except httpx.HTTPStatusError as e:
        logger.error("editMessageReplyMarkup вернул %s", e.response.status_code)
    except Exception:
        logger.exception("не смог обновить кнопки")


# ===== Форматтеры =====

def format_leads_list(leads: list[dict], stage: str | None) -> str:
    """Текст /leads: имя, номер, стадия, режим — по-человечески."""
    head = "📋 Активные лиды"
    if stage:
        head += f" · {funnel.stage_label(stage)}"
    if not leads:
        return head + "\n\nПока никого."
    lines = [head, ""]
    for ld in leads:
        name = ld.get("whatsapp_name") or ld.get("name") or "без имени"
        mode = ld.get("mode") or "auto"
        mode_mark = " ✋ отвечает человек" if mode == "manual" else ""
        lines.append(f"• {name} — {funnel.stage_label(ld.get('funnel_stage'))}{mode_mark}")
        lines.append(f"    {_digits(ld.get('phone', ''))}")
    lines.append("\n👉 Подробнее: /lead и номер")
    return "\n".join(lines)


def format_lead_card(lead: dict, history: list[dict], whitelisted: bool) -> tuple[str, dict]:
    """Текст+клавиатура карточки лида для /lead и кнопки 'Карточка'."""
    name = lead.get("whatsapp_name") or lead.get("name") or "лид"
    phone = lead.get("phone", "")
    mode = lead.get("mode") or "auto"
    lines = [
        f"📇 {name}",
        f"📱 {_digits(phone)}",
        f"Этап: {funnel.stage_label(lead.get('funnel_stage'))}",
    ]
    # Состояние переписки: один текст для всех случаев «бот не пишет» (ручной режим/клиент).
    if lead.get("do_not_contact"):
        lines.append("🔕 Бот больше не пишет")
    elif mode == "manual" or whitelisted:
        lines.append("Отвечает человек, бот молчит ✋")
    else:
        lines.append("Отвечает бот 🤖")
    red = actions.red_pendiente(lead)
    if red:
        lines.append(f"⏳ Ждет одобрения: вместо фото прислал {red}")
    # Необязательные поля — показываем только заполненные.
    extras = []
    if lead.get("age"):
        extras.append(f"возраст {lead['age']}")
    if lead.get("is_single") is not None:
        extras.append("холост" if lead["is_single"] else "не холост")
    if lead.get("city"):
        extras.append(str(lead["city"]))
    if lead.get("profession"):
        extras.append(str(lead["profession"]))
    if extras:
        lines.append("О нём: " + ", ".join(extras))

    lines.append("\n💬 Последняя переписка:")
    if not history:
        lines.append("  (пусто)")
    else:
        for m in history:
            # Кто написал: клиент / бот (авто-ответ) / оператор (вручную).
            who = {"lead": "Клиент", "manager": "Оператор", "anna": "Бот"}.get(m.get("sender"))
            if who is None:
                who = "Клиент" if m.get("direction") == "inbound" else "Бот"
            body = (m.get("text") or "[медиа]").replace("\n", " ")
            if len(body) > 80:
                body = body[:77] + "…"
            lines.append(f"  {who}: {body}")

    kb = escalation.card_action_kb(phone, is_manual=(mode == "manual"))
    return "\n".join(lines), kb


# ===== Точка входа (из вебхука) =====

async def handle_update(update: dict) -> None:
    """Разобрать Telegram update. Никогда не бросает (вебхук должен вернуть ok)."""
    try:
        if "callback_query" in update:
            await _handle_callback(update["callback_query"])
        elif "message" in update:
            await _handle_message(update["message"])
        else:
            logger.debug("manager_bot: update без message/callback_query, пропуск")
    except Exception:
        logger.exception("manager_bot: сбой обработки update")


# ===== Команды =====

async def _handle_message(message: dict) -> None:
    from_id = (message.get("from") or {}).get("id")
    chat_id = (message.get("chat") or {}).get("id")
    text = (message.get("text") or "").strip()

    control = _control_action(text)
    if control:
        if not is_admin(from_id):
            logger.warning("manager_bot: управление ботом от неавторизованного id=%s — игнор",
                           from_id)
            return
        logger.info("manager_bot: управление %r от id=%s", text, from_id)
        try:
            await control(chat_id, message.get("from") or {})
        except Exception:
            logger.exception("manager_bot: управление %r упало", text)
            await _reply(chat_id, "⚠️ Что-то пошло не так.")
        return

    if not is_admin(from_id):
        logger.warning("manager_bot: команда от неавторизованного id=%s", from_id)
        contact = settings.support_contact or "администратору"
        await _reply(
            chat_id,
            "🔒 Это закрытый личный бот — доступ только у своих.\n\n"
            f"Если нужен доступ, напиши {contact}.",
            _access_request_kb(),
        )
        return

    # ответ на «✏️ Свой текст» после созвона — это текст задачи (post_call, 2026-12-02)
    try:
        import post_call
        if await post_call.on_text(chat_id, from_id, text):
            return
    except Exception:
        logger.exception("manager_bot: свой текст задачи упал")
        await _reply(chat_id, "⚠️ Что-то пошло не так.")
        return

    if not text.startswith("/"):
        await _reply(chat_id, HELP_TEXT)
        return

    parts = text.split()
    cmd = parts[0].lower().split("@", 1)[0]  # /cmd@bot в группах → /cmd
    args = parts[1:]
    logger.info("manager_bot: команда %r от id=%s", text, from_id)

    handlers = {
        "/start": _cmd_help,
        "/help": _cmd_help,
        "/crm": _cmd_crm,
        "/leads": _cmd_leads,
        "/lead": _cmd_lead,
        "/takeover": _cmd_takeover,
        "/release": _cmd_release,
        "/stop": _cmd_block,
        "/client_add": _cmd_wl_add,
        "/client_remove": _cmd_wl_remove,
        "/clients": _cmd_wl_list,
        "/event": _cmd_event,
        "/set_event": _cmd_set_event,
        "/event_off": _cmd_event_off,
        "/set_event_link": _cmd_set_event_link,
        "/set_course_link": _cmd_set_course_link,
        "/set_invitation": _cmd_set_invitation,
        "/invitation_on": _cmd_invitation_on,
        "/invitation_off": _cmd_invitation_off,
    }
    handler = handlers.get(cmd)
    if not handler:
        await _reply(chat_id, "Не знаю такой команды 🤔\n\n" + HELP_TEXT)
        return
    try:
        await handler(chat_id, args, message.get("from") or {})
    except Exception:
        logger.exception("manager_bot: команда %s упала", cmd)
        await _reply(chat_id, "⚠️ Что-то пошло не так.")


async def _cmd_help(chat_id, args, frm) -> None:
    # Кнопка «Открыть CRM» (Web App) прямо под приветствием.
    await _reply(chat_id, HELP_TEXT, _crm_kb())
    # У сообщения одна клавиатура: постоянные кнопки управления — отдельным сообщением.
    await _reply(chat_id, "Кнопки управления ботом — внизу экрана 👇", _control_kb())


def _control_kb() -> dict:
    """Постоянная клавиатура внизу чата (reply keyboard): стоп / включить / статус."""
    return {"keyboard": [[{"text": BTN_STOP}, {"text": BTN_START}], [{"text": BTN_STATUS}]],
            "resize_keyboard": True, "is_persistent": True}


def _control_action(text: str):
    """Нажатие кнопки или команда управления ботом → обработчик, иначе None."""
    by_text = {BTN_STOP: _bot_stop, BTN_START: _bot_start, BTN_STATUS: _bot_status}
    try:
        # у кого CRM на EN, нижние кнопки подписаны по-английски — нажатие приходит английским текстом
        import textos_en
        by_text.update({textos_en.traducir(k): v for k, v in list(by_text.items())})
    except Exception:
        logger.exception("manager_bot: английские подписи кнопок управления не прочитались")
    if text in by_text:
        return by_text[text]
    if text.startswith("/"):
        cmd = text.split()[0].lower().split("@", 1)[0]
        return {"/stop_bot": _bot_stop, "/start_bot": _bot_start,
                "/status": _bot_status}.get(cmd)
    return None


def _admin_id(frm: dict) -> int | None:
    try:
        return int((frm or {}).get("id"))
    except (TypeError, ValueError):
        return None


async def _bot_stop(chat_id, frm) -> None:
    """Пауза сразу, без подтверждения — тем же set_setting, что и тумблер в CRM."""
    try:
        paused = (await db.get_settings(["bot_paused"])).get("bot_paused") == "1"
    except Exception:
        logger.exception("manager_bot: не прочитала bot_paused — всё равно ставлю паузу")
        paused = False
    if paused:
        await _reply(chat_id, "Бот уже на паузе. Лидам сейчас отвечаешь только ты.")
        return
    await db.set_setting("bot_paused", "1")
    logger.warning("manager_bot: бот поставлен на паузу (%s)", _actor(frm))
    await _reply(chat_id, STOP_TEXT)
    await escalation.notify_admins(f"⏸ Бот остановлен (кем: {_actor(frm)})",
                                   exclude_id=_admin_id(frm))


async def _bot_start(chat_id, frm) -> None:
    """Включение — только если открыто tg_resume_enabled='1', и только после «Да, включить»."""
    s = await db.get_settings(["bot_paused", TG_RESUME_KEY])
    if s.get(TG_RESUME_KEY) != "1":
        await _reply(chat_id, RESUME_CLOSED_TEXT)
        return
    if s.get("bot_paused") != "1":
        await _reply(chat_id, "Бот уже включён и отвечает лидам.")
        return
    await _reply(chat_id, "Включить бота? Он начнёт отвечать лидам.", {
        "inline_keyboard": [[
            {"text": "Да, включить", "callback_data": f"{CB_BOT}:resume_yes:{int(time.time())}"},
            {"text": "Отмена", "callback_data": f"{CB_BOT}:resume_no"},
        ]]})


async def _bot_status(chat_id, frm) -> None:
    """Только чтение: флаги + сколько лидов в ручном режиме."""
    s = await db.get_settings(["bot_paused", "scheduler_enabled", "event_active", "reply_mode"])
    manual = await db.count_manual_leads()
    try:
        cost = await db.get_daily_amount("rag_cost_usd")
    except Exception:
        cost = None

    def flag(key: str, on: str, off: str) -> str:
        v = s.get(key)
        return f"{key} = {v if v is not None else '—'} ({on if v == '1' else off})"

    await _reply(chat_id, "📊 Статус\n"
                 + flag("bot_paused", "⏸ на паузе", "▶️ отвечает лидам") + "\n"
                 + flag("scheduler_enabled", "авто-рассылки вкл", "авто-рассылки выкл") + "\n"
                 + flag("event_active", "ивент вкл", "ивент выкл") + "\n"
                 + f"reply_mode = {s.get('reply_mode') or 'legacy'}\n"
                 + f"Лидов в ручном режиме: {manual}\n"
                 + _cost_line(cost))


def _cost_line(cost: float | None) -> str:
    """Расход OpenAI режима rag за сегодня (по Мехико); больше $5 — предупреждение."""
    if cost is None:
        return "Расход rag сегодня: не прочитался"
    warn = " ⚠️ больше $5 за день" if cost > 5 else ""
    return f"Расход rag сегодня: ${cost:.2f}{warn}"


async def _cb_bot_control(chat_id, cb_id, action, frm, message_id=None) -> None:
    """«Да, включить» / «Отмена». Флаг tg_resume_enabled проверяем ещё раз в момент нажатия."""
    await _edit_reply_markup(chat_id, message_id, {"inline_keyboard": []})  # убрать кнопки
    if action == "resume_no":
        await _answer_callback(cb_id, "Отменено")
        await _reply(chat_id, "Отменено, бот остаётся на паузе.")
        return
    action, _, ts = action.partition(":")
    if action != "resume_yes":
        await _answer_callback(cb_id, "Не понял действие")
        return
    # Старая кнопка (нажали спустя время) — не включаем без свежего подтверждения.
    if not ts.isdigit() or time.time() - int(ts) > RESUME_CONFIRM_TTL_SEC:
        await _answer_callback(cb_id, "Устарело")
        await _reply(chat_id, "Подтверждение устарело. Нажми «▶️ Включить бота» ещё раз.")
        return
    s = await db.get_settings(["bot_paused", TG_RESUME_KEY])
    if s.get(TG_RESUME_KEY) != "1":
        await _answer_callback(cb_id, "Закрыто")
        await _reply(chat_id, RESUME_CLOSED_TEXT)
        return
    if s.get("bot_paused") != "1":
        await _answer_callback(cb_id, "Уже включён")
        await _reply(chat_id, "Бот уже включён и отвечает лидам.")
        return
    # граница запуска и список Ане и Арине одной операцией (решение владелицы 2026-10-26)
    import golive
    await golive.activar(f"Telegram: {_actor(frm)}")
    logger.warning("manager_bot: бот включён (%s)", _actor(frm))
    await _answer_callback(cb_id, "Включён")
    await _reply(chat_id, "▶️ Бот включён и отвечает лидам. Кто писал во время паузы, "
                          "бот не подхватит: их открывай вручную.")
    await escalation.notify_admins(f"▶️ Бот включён (кем: {_actor(frm)})",
                                   exclude_id=_admin_id(frm))


async def _cmd_leads(chat_id, args, frm) -> None:
    # Фильтр по этапу — необязательный; если непонятный, просто показываем всех.
    stage = args[0] if (args and args[0] in funnel.FUNNEL_STAGES) else None
    leads = await db.list_active_leads(15, stage)
    await _reply(chat_id, format_leads_list(leads, stage))


# вердикты Vision, при которых бот попросил другое фото или отклонил его
REJECTED_PHOTO = ("retry", "reject")


async def _show_card(chat_id, phone: str) -> None:
    """Отправить карточку лида (текст+кнопки) + его фото ОДНИМ альбомом, если больше
    одного (2026-08-15, было — N отдельных сообщений "ещё фото"). Общее для /lead и
    кнопки 'Карточка'.

    Текст всегда отдельным сообщением: у Telegram media group НЕТ inline-кнопок вообще
    (ограничение API), поэтому карточку+кнопки больше не пытаемся приклеить подписью
    к первому фото — так альбом остаётся настоящим альбомом (свайп по фото), а кнопки
    управления никуда не деваются.
    """
    lead = await db.get_lead_by_phone(phone)
    if not lead:
        await _reply(chat_id, f"Не нашла такого человека: {_digits(phone)}")
        return
    history = await db.get_conversation_history(phone, 10)
    whitelisted = await db.is_whitelisted(phone)
    text, kb = format_lead_card(lead, history, whitelisted)
    await _reply(chat_id, text, kb)
    photos = await db.get_lead_photos(phone)
    # фото, которые бот не принял (дети, женщина, размыто), не показываем как фото лида:
    # в альбоме они выглядели одобренными (Рита 2026-12-02, «фото детей пропустил»)
    shown = [p for p in photos if p.get("storage_url") and p.get("vision_verdict") not in REJECTED_PHOTO]
    hidden = sum(1 for p in photos if p.get("storage_url") and p.get("vision_verdict") in REJECTED_PHOTO)
    urls = [p["storage_url"] for p in shown]
    if len(urls) == 1:
        await _send_photo(chat_id, urls[0])
    elif urls:
        await _send_media_group(chat_id, urls)
    if hidden:
        await _reply(chat_id, f"Еще фото, которые бот не принял: {hidden}. Они в CRM с пометкой «Не подошло».")


async def _cmd_lead(chat_id, args, frm) -> None:
    if not args:
        await _reply(chat_id, "Формат: /lead и номер")
        return
    phone = _norm_phone(args[0])
    if not phone:
        await _reply(chat_id, f"Не похоже на номер: {args[0]}")
        return
    await _show_card(chat_id, phone)


async def _cmd_takeover(chat_id, args, frm) -> None:
    phone = _norm_phone(args[0]) if args else None
    if not phone:
        await _reply(chat_id, "Формат: /takeover и номер")
        return
    sender.note_human_takeover(phone)   # бот не досылает начатый ответ
    found = await db.set_manual(phone)
    await _reply(chat_id, f"✋ Бот молчит в чате с {_digits(phone)}."
                 if found else f"Не нашла такого человека: {_digits(phone)}")


async def _cmd_release(chat_id, args, frm) -> None:
    phone = _norm_phone(args[0]) if args else None
    if not phone:
        await _reply(chat_id, "Формат: /release и номер")
        return
    # resume_lead (не set_auto!): «Вернуть боту» должна снимать и manual-takeover,
    # И блокировку (do_not_contact) — этой же кнопкой/командой отменяют оба случая
    # (card_action_kb и block_action_kb используют один и тот же callback "release").
    found = await db.resume_lead(phone)
    await _reply(chat_id, f"🤖 Бот снова отвечает {_digits(phone)}."
                 if found else f"Не нашла такого человека: {_digits(phone)}")


async def _cmd_block(chat_id, args, frm) -> None:
    phone = _norm_phone(args[0]) if args else None
    if not phone:
        await _reply(chat_id, "Формат: /stop и номер")
        return
    lead = await db.get_lead_by_phone(phone)
    if not lead:
        await _reply(chat_id, f"Не нашла такого человека: {_digits(phone)}")
        return
    reason = " ".join(args[1:]) or "прекращено вручную"
    sender.note_human_takeover(phone)
    await db.block_lead(phone, reason)
    await _reply(chat_id, f"🔕 Бот больше не пишет {_digits(phone)}.")


async def _cmd_wl_add(chat_id, args, frm) -> None:
    if len(args) < 2:
        await _reply(chat_id, "Формат: /client_add, номер и кто это (например: /client_add 5215512345678 клиент с прошлого месяца)")
        return
    reason = " ".join(args[1:])
    try:
        await db.add_to_whitelist(args[0], reason, _actor(frm))
    except ValueError:
        await _reply(chat_id, f"Не похоже на номер: {args[0]}")
        return
    await _reply(chat_id, f"⭐ {_digits(_norm_phone(args[0]))} — добавлен в клиенты. Бот ему не пишет.")


async def _cmd_wl_remove(chat_id, args, frm) -> None:
    phone = _norm_phone(args[0]) if args else None
    if not phone:
        await _reply(chat_id, "Формат: /client_remove и номер")
        return
    await db.remove_from_whitelist(phone)
    await _reply(chat_id, f"{_digits(phone)} — убран из клиентов. Бот снова отвечает.")


async def _cmd_wl_list(chat_id, args, frm) -> None:
    rows = await db.list_whitelist()
    if not rows:
        await _reply(chat_id, "Пока нет клиентов.")
        return
    lines = ["⭐ Клиенты:", ""]
    for r in rows:
        note = r.get("reason")
        lines.append(f"• {_digits(r.get('phone', ''))}" + (f" — {note}" if note else ""))
    await _reply(chat_id, "\n".join(lines))


# ===== Настройки ивента (блок 13) =====

async def _cmd_event(chat_id, args, frm) -> None:
    """Показать текущие настройки ивента, ссылок и приглашения."""
    s = await db.get_settings(["event_active", "event_date", "event_time",
                               "event_address", "event_link", "course_link",
                               "invitation_url", "invitation_ready"])
    active = s.get("event_active") == "1"
    inv_ready = s.get("invitation_ready") == "1"
    lines = [
        "🎟 Ивент",
        f"Статус: {'включён ✅' if active else 'выключен ⛔'}",
        f"Дата: {s.get('event_date') or '—'}",
        f"Время: {s.get('event_time') or '—'}",
        f"Адрес: {s.get('event_address') or '—'}",
        f"Ссылка оплаты/брони: {s.get('event_link') or '—'}",
        "",
        f"Картинка-приглашение: {'готова ✅' if inv_ready else 'не готова ⛔'}",
        f"URL картинки: {s.get('invitation_url') or '—'}",
        "",
        f"📚 Ссылка на курсы: {s.get('course_link') or '— (не задана, курсы не предлагаются)'}",
        "",
        "Изменить: /set_event 2026-08-15 20:30 | Av. Reforma 123, CDMX",
        "Оплата: /set_event_link <url>   Курсы: /set_course_link <url>",
        "Картинка: /set_invitation <url>, потом /invitation_on",
    ]
    await _reply(chat_id, "\n".join(lines))


async def _cmd_set_event_link(chat_id, args, frm) -> None:
    """Ссылка на оплату/бронь ивента — попадает в напоминания через [event_link]."""
    if not args or not args[0].lower().startswith("http"):
        await _reply(chat_id, "Формат: /set_event_link <url>")
        return
    await db.set_setting("event_link", args[0].strip())
    await _reply(chat_id, "💳 Ссылка на оплату/бронь сохранена — попадёт в напоминания об ивенте.")


async def _cmd_set_course_link(chat_id, args, frm) -> None:
    """Ссылка на курсы — применяется во всех отказных сценариях через [course_link]."""
    if not args or not args[0].lower().startswith("http"):
        await _reply(chat_id, "Формат: /set_course_link <url>")
        return
    await db.set_setting("course_link", args[0].strip())
    await _reply(chat_id, "📚 Ссылка на курсы сохранена — применится сразу во всех сообщениях, "
                          "где предлагаем курсы.")


async def _cmd_set_event(chat_id, args, frm) -> None:
    """Задать дату/время/адрес: /set_event 2026-08-15 20:30 | Адрес. Включает ивент."""
    raw = " ".join(args)
    if "|" not in raw:
        await _reply(chat_id, "Формат: /set_event ГГГГ-ММ-ДД ЧЧ:ММ | Адрес\n"
                              "Например: /set_event 2026-08-15 20:30 | Av. Reforma 123, CDMX")
        return
    left, address = raw.split("|", 1)
    address = address.strip()
    parts = left.split()
    date = parts[0] if parts else ""
    time = " ".join(parts[1:]).strip()
    # Валидация даты (иначе планировщик не распознает и просто пропустит).
    import datetime as _dt
    try:
        _dt.datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        await _reply(chat_id, f"Дата должна быть ГГГГ-ММ-ДД, а не {date!r}")
        return
    if not address:
        await _reply(chat_id, "Не хватает адреса после «|».")
        return
    if not time:
        await _reply(chat_id, "Не хватает времени. Формат: /set_event 2026-08-15 20:30 | Адрес")
        return
    await db.set_setting("event_date", date)
    await db.set_setting("event_time", time)
    await db.set_setting("event_address", address)
    await db.set_setting("event_active", "1")
    await _reply(chat_id, f"🎟 Ивент включён.\nДата: {date}  Время: {time or '—'}\n"
                          f"Адрес: {address}\n\nНапоминания уйдут за день и в день ивента.")


async def _cmd_event_off(chat_id, args, frm) -> None:
    await db.set_setting("event_active", "0")
    await _reply(chat_id, "⛔ Ивент выключен — напоминания слаться не будут.")


async def _cmd_set_invitation(chat_id, args, frm) -> None:
    """Задать URL картинки-приглашения. Готовность включается отдельно /invitation_on."""
    if not args:
        await _reply(chat_id, "Формат: /set_invitation <url картинки>")
        return
    url = args[0].strip()
    if not url.lower().startswith("http"):
        await _reply(chat_id, f"Нужен URL (http…), а не {url!r}")
        return
    await db.set_setting("invitation_url", url)
    await db.set_setting("invitation_ready", "0")  # после смены URL — заново подтвердить
    await _reply(chat_id, "🖼 URL картинки сохранён. Пока НЕ отправляется — включи /invitation_on, "
                          "когда убедишься что картинка та.")


async def _cmd_invitation_on(chat_id, args, frm) -> None:
    url = await db.get_setting("invitation_url")
    if not url:
        await _reply(chat_id, "Сначала задай картинку: /set_invitation <url>")
        return
    await db.set_setting("invitation_ready", "1")
    await _reply(chat_id, "✅ Картинка-приглашение готова — бот будет её отправлять.")


async def _cmd_invitation_off(chat_id, args, frm) -> None:
    await db.set_setting("invitation_ready", "0")
    await _reply(chat_id, "⛔ Отправка картинки-приглашения выключена.")


# ===== Callback-кнопки =====

async def _handle_callback(cq: dict) -> None:
    from_id = (cq.get("from") or {}).get("id")
    token = _quien.set(from_id)
    try:
        await _handle_callback_inner(cq, from_id)
    finally:
        _quien.reset(token)


async def _handle_callback_inner(cq: dict, from_id) -> None:
    cb_id = cq.get("id", "")
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    message_id = msg.get("message_id")

    if not is_admin(from_id):
        logger.warning("manager_bot: callback от неавторизованного id=%s", from_id)
        await _answer_callback(cb_id, "Нет доступа")
        return

    # message=None у Telegram, если сообщение с кнопкой удалено/старше 48ч — отвечать некуда.
    if not chat_id:
        await _answer_callback(cb_id, "Сообщение недоступно")
        return

    data = cq.get("data") or ""
    logger.info("manager_bot: callback %r от id=%s", data, from_id)
    if data.startswith(CB_BOT + ":"):
        try:
            await _cb_bot_control(chat_id, cb_id, data.split(":", 1)[1],
                                  cq.get("from") or {}, message_id)
        except Exception:
            logger.exception("manager_bot: callback %s упал", data)
            await _answer_callback(cb_id, "Ошибка")
            await _reply(chat_id, "⚠️ Что-то пошло не так.")
        return
    if data.startswith("pc:"):
        # «Как прошел созвон?»: итог, задача, этап (post_call, 2026-12-02)
        import post_call
        try:
            note = await post_call.handle_callback(chat_id, message_id, cq.get("from") or {}, data,
                                                   _actor(cq.get("from") or {}))
            await _answer_callback(cb_id, note)
        except Exception as e:
            logger.exception("manager_bot: callback %s упал", data)
            await escalation.notify_error("post_call.callback", repr(e))
            await _answer_callback(cb_id, "Ошибка")
            await _reply(chat_id, "⚠️ Что-то пошло не так, отметь в CRM.")
        return
    parts = data.split(":", 2)
    if len(parts) != 3 or parts[0] != escalation.CB:
        await _answer_callback(cb_id, "Не понял действие")
        return
    _, action, phone = parts

    dispatch = {
        "takeover": _cb_takeover,
        "release": _cb_release,
        "block": _cb_block,
        "card": _cb_card,
        "photo_ok": _cb_photo_ok,
        "photo_retry": _cb_photo_retry,
        "photo_reject": _cb_photo_reject,
        "red_ok": _cb_red_ok,
        "red_foto": _cb_red_foto,
        "payment_ok": _cb_payment_ok,
        "payment_event": _cb_payment_event,
        "payment_client": _cb_payment_client,
        "enc_no": _cb_encuesta_no,
        "enc_ok": _cb_encuesta_ok,
    }
    handler = dispatch.get(action)
    if not handler:
        await _answer_callback(cb_id, "Неизвестное действие")
        return
    try:
        await handler(chat_id, cb_id, phone, message_id)
    except Exception:
        logger.exception("manager_bot: callback %s упал", action)
        await _answer_callback(cb_id, "Ошибка")
        await _reply(chat_id, "⚠️ Что-то пошло не так.")


async def _cb_encuesta_no(chat_id, cb_id, phone, message_id=None) -> None:
    """Опрос после ивента: гость не пришёл — убрать из списка (2026-11-03)."""
    import encuesta
    fecha = ((await db.get_settings(["event_date"])).get("event_date") or "").strip()
    await encuesta.excluir(phone, fecha)
    await _answer_callback(cb_id, "Убрала")
    await _reply(chat_id, f"❌ {_digits(phone)} убран из опроса после ивента {fecha}.")


async def _cb_encuesta_ok(chat_id, cb_id, fecha, message_id=None) -> None:
    """Опрос после ивента: Аня подтвердила список (2026-11-03). Уйдёт на следующий день после ивента в 12:00,
    если включён ключ post_event_survey_enabled."""
    import encuesta
    s = await db.get_settings(["event_date", encuesta.KEY])
    if fecha != (s.get("event_date") or "").strip():
        await _answer_callback(cb_id, "Это список прошлого ивента")
        return
    first = await encuesta.confirmar(fecha)
    n = len(await encuesta.lista_final(s))
    await _answer_callback(cb_id, "Подтверждено" if first else "Уже подтверждено")
    estado = "" if (s.get(encuesta.KEY) or "0") == "1" else " Опрос сейчас выключен (post_event_survey_enabled=0): не уйдёт."
    await _reply(chat_id, f"✅ Список опроса после ивента {fecha} подтверждён: {n} гостей.{estado}")


async def _cb_takeover(chat_id, cb_id, phone, message_id=None) -> None:
    sender.note_human_takeover(phone)   # бот не досылает начатый ответ
    found = await db.set_manual(phone)
    await _answer_callback(cb_id, "Готово" if found else "Не нашла")
    if not found:
        await _reply(chat_id, f"Не нашла такого человека: {_digits(phone)}")
        return
    await _reply(chat_id, f"✋ Бот молчит в чате с {_digits(phone)}.")
    # Кнопка на этом же сообщении сразу становится «Вернуть боту».
    await _edit_reply_markup(chat_id, message_id, escalation.card_action_kb(phone, is_manual=True))


# Чат вернули боту, но сам он лиду не ответит (2026-12-08): подсказка тому, кто нажал (RU / EN по языку CRM)
_ESPERA_TXT = {
    "viejo": ("Лид ждет ответа больше 12 часов. На такое старое бот сам не отвечает, напиши ему.",
              "The lead has been waiting over 12 hours. The bot doesn't answer messages that old, please write to him."),
    "foto": ("Фото лида ждет проверки. Бот продолжит, когда решишь по фото кнопками.",
             "The lead's photo is waiting for review. The bot will continue once you decide with the buttons."),
}


async def _cb_release(chat_id, cb_id, phone, message_id=None) -> None:
    # resume_lead (не set_auto!): «Вернуть боту» должна снимать и manual-takeover,
    # И блокировку (do_not_contact) — этой же кнопкой отменяют оба случая
    # (card_action_kb и block_action_kb используют один и тот же callback "release").
    try:
        before = await db.get_lead_by_phone(phone)       # был ли «не писать» — тогда на старое не отвечаем
    except Exception:
        logger.exception("release: не прочитала лида %s — бот не продолжит сам", phone)
        before = None
    found = await db.resume_lead(phone)
    await _answer_callback(cb_id, "Готово" if found else "Не нашла")
    if not found:
        await _reply(chat_id, f"Не нашла такого человека: {_digits(phone)}")
        return
    await _reply(chat_id, f"🤖 Бот снова отвечает в чате с {_digits(phone)}.")
    if before and not before.get("do_not_contact"):
        # лид уже ждет ответа — бот отвечает сразу (Рита 2026-12-07); после снятия «не писать» — нет
        import main
        espera = await main.que_espera(phone)
        if espera in _ESPERA_TXT:
            import post_call
            en = await post_call.lang_of(int(chat_id)) == "en" if str(chat_id).lstrip("-").isdigit() else False
            await _reply(chat_id, _ESPERA_TXT[espera][1 if en else 0])
        main.continuar_en_fondo(phone)
    # Кнопка возвращается к «Общаться лично».
    await _edit_reply_markup(chat_id, message_id, escalation.card_action_kb(phone, is_manual=False))


async def _cb_block(chat_id, cb_id, phone, message_id=None) -> None:
    lead = await db.get_lead_by_phone(phone)
    if not lead:
        await _answer_callback(cb_id, "Не нашла")
        await _reply(chat_id, f"Не нашла такого человека: {_digits(phone)}")
        return
    sender.note_human_takeover(phone)
    await db.block_lead(phone, "прекращено кнопкой (менеджер)")
    await _answer_callback(cb_id, "Готово")
    await _reply(chat_id, f"🔕 Бот больше не пишет {_digits(phone)}.")


async def _cb_card(chat_id, cb_id, phone, message_id=None) -> None:
    await _answer_callback(cb_id)
    await _show_card(chat_id, phone)


_FOTO_MSG = {
    "ok": {"ok": ("Одобрено", "✅ Фото ок! Бот продолжает переписку с {d}."),
           "otra": ("Просим другое", "🔄 Бот попросил у {d} другое фото."),
           "no": ("Отклонено", "🔕 Фото не подошло, бот больше не пишет {d}.")},
    "ya": ("Уже решено", "По фото {d} уже решили."),
    "stop": ("Уже не общаюсь", "⚠️ Бот уже не пишет {d}, действие отменено."),
    "no_lead": ("Не нашла", "Не нашла такого человека: {d}"),
    "error": ("Не получилось", "⚠️ Решение записала, но бот не смог написать {d}. Напиши ему сама."),
}


async def _cb_foto(chat_id, cb_id, phone, accion: str) -> None:
    """Решение по пограничному фото — общая логика с карточкой CRM (actions.decidir_foto, 2026-12-07)."""
    st = await actions.decidir_foto(phone, accion)
    short, text = _FOTO_MSG["ok"][accion] if st == "ok" else _FOTO_MSG[st]
    await _answer_callback(cb_id, short)
    await _reply(chat_id, text.format(d=_digits(phone)))


async def _cb_photo_ok(chat_id, cb_id, phone, message_id=None) -> None:
    await _cb_foto(chat_id, cb_id, phone, "ok")


async def _cb_photo_retry(chat_id, cb_id, phone, message_id=None) -> None:
    await _cb_foto(chat_id, cb_id, phone, "otra")


async def _cb_photo_reject(chat_id, cb_id, phone, message_id=None) -> None:
    await _cb_foto(chat_id, cb_id, phone, "no")


# ===== Соцсеть вместо фото: бот ждёт одобрения (решение 2026-11-27, логика — actions) =====

_RED_STATUS = {
    "no_lead": ("Не нашла", "Не нашла такого человека: {d}"),
    "stop": ("Бот не пишет", "⚠️ Бот не пишет {d} (стоп или клиент агентства), действие отменено."),
    "ya": ("Уже решено", "По {d} уже решили, бот ведет переписку сам."),
}


async def _log_red(phone: str, action: str) -> None:
    """В ленту карточки CRM: кто решил по соцсети (кнопка в Telegram). Сбой записи — только лог."""
    try:
        await db.log_manager_action(phone, action, "telegram")
    except Exception:
        logger.exception("не записала %s в историю [%s]", action, phone)


async def _cb_red_ok(chat_id, cb_id, phone, message_id=None) -> None:
    """«Подходит»: как одобренное фото, бот продолжает переписку."""
    res = await actions.aprobar_red(phone)
    if res in ("ok", "manual"):
        await _log_red(phone, "red_social_ok")
    if res == "ok":
        await _answer_callback(cb_id, "Подходит")
        await _reply(chat_id, f"✅ Профиль подходит. Бот продолжает переписку с {_digits(phone)}.")
        return
    if res == "manual":
        await _answer_callback(cb_id, "Одобрено")
        await _reply(chat_id, f"✅ Профиль одобрен. Чат с {_digits(phone)} ведет человек, поэтому бот не пишет. "
                              "Чтобы бот продолжил, нажми «Вернуть боту».")
        return
    if res == "error":
        await _answer_callback(cb_id, "Ошибка")
        await _reply(chat_id, f"⚠️ Профиль одобрен, но бот не смог написать {_digits(phone)}. Напиши ему сама.")
        return
    corto, largo = _RED_STATUS[res]
    await _answer_callback(cb_id, corto)
    await _reply(chat_id, largo.format(d=_digits(phone)))


async def _cb_red_foto(chat_id, cb_id, phone, message_id=None) -> None:
    """«Попросить фото»: бот просит фото её фразой и дальше ведёт сам."""
    res = await actions.pedir_foto_tras_red(phone)
    if res in ("ok", "manual"):
        await _log_red(phone, "red_social_foto")
    if res == "manual":
        await _answer_callback(cb_id, "Чат ведет человек")
        await _reply(chat_id, f"Чат с {_digits(phone)} ведет человек, бот не пишет. Попроси фото сама.")
        return
    if res == "ok":
        await _answer_callback(cb_id, "Просим фото")
        await _reply(chat_id, f"📸 Бот попросил у {_digits(phone)} фото.")
        return
    if res == "error":
        await _answer_callback(cb_id, "Ошибка")
        await _reply(chat_id, f"⚠️ Не получилось попросить фото у {_digits(phone)}. Напиши ему сама.")
        return
    corto, largo = _RED_STATUS[res]
    await _answer_callback(cb_id, corto)
    await _reply(chat_id, largo.format(d=_digits(phone)))


# ===== Подтверждение оплаты (блок 13) =====

async def _cb_payment_ok(chat_id, cb_id, phone, message_id=None) -> None:
    """Подтвердить оплату. Стадия по selected_service; если неоднозначно — спросить кнопками."""
    lead = await db.get_lead_by_phone(phone)
    if not lead:
        await _answer_callback(cb_id, "Не нашла")
        await _reply(chat_id, f"Не нашла такого человека: {_digits(phone)}")
        return
    target = actions.stage_for_service(lead.get("selected_service"))
    if target is None:
        # Непонятно за что оплата → уточняющие кнопки (ивент / подписка).
        await _answer_callback(cb_id, "За что оплата?")
        await _reply(chat_id, f"За что оплата у {_digits(phone)}?",
                     escalation.payment_target_kb(phone))
        return
    await actions.confirm_payment(phone, target, source="manual")
    await _answer_callback(cb_id, "Оплата подтверждена")
    await _reply(chat_id, f"✅ Оплата подтверждена, {_digits(phone)} → {funnel.stage_label(target)}.")


async def _cb_payment_event(chat_id, cb_id, phone, message_id=None) -> None:
    await actions.confirm_payment(phone, "event_attended", source="manual")
    await _answer_callback(cb_id, "Подтверждено")
    await _reply(chat_id, f"✅ Оплата за ивент подтверждена, {_digits(phone)} → {funnel.stage_label('event_attended')}.")


async def _cb_payment_client(chat_id, cb_id, phone, message_id=None) -> None:
    await actions.confirm_payment(phone, "client_agency", source="manual")
    await _answer_callback(cb_id, "Подтверждено")
    await _reply(chat_id, f"✅ Оплата услуги подтверждена, {_digits(phone)} → {funnel.stage_label('client_agency')}.")
