"""Telegram-алерты: business (бот «Лиды») и technical (бот «Ошибки»).

Business (Ане, TG_MANAGER_*): эскалация / VIP-клиент написал / блокировка. По-человечески,
с кликабельной wa.me-ссылкой, без throttle (каждый лид виден).
Technical (разработке, TG_ALERTS_*): рантайм-ошибки с диагностикой; throttle 5 мин на
(where, phone) — защита от шторма.

Никогда не роняет основной поток: сбой Telegram / пустой токен → лог, без исключения.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta, timezone

import httpx

import funnel
from config import settings
from phones import is_tg

logger = logging.getLogger("matchmatch.escalation")

TECH_THROTTLE_SEC = 300  # 5 минут на (where, phone) для technical-алертов
# In-memory throttle: ключ → время последней отправки (loop.time()). 1 процесс — достаточно.
_last_sent: dict[tuple, float] = {}


TG_CHAT_HINT = "в мини-CRM (лид из Telegram-бота)"


def _wa_link(phone: str, lead: dict | None = None) -> str:
    """Кликабельная ссылка на чат: wa.me/<только цифры> (срезаем префикс wa_).

    Лид из Telegram-бота: переписка идёт через бота, писать ему — из мини-CRM, чтобы бот это
    видел. Если известны его @username или номер (2026-11-26) — добавляем, чтобы найти лично:
    t.me/<username> (только по username: ссылка по id в алерте может не пройти из-за приватности)."""
    if is_tg(phone):
        extra = (lead or {}).get("extra_data")
        extra = extra if isinstance(extra, dict) else {}
        parts = [TG_CHAT_HINT]
        if extra.get("tg_username"):
            parts.append(f"лично: t.me/{extra['tg_username']} (сначала «Общаться лично»)")
        if extra.get("contact_phone"):
            parts.append(f"тел.: {extra['contact_phone']}")
        return " · ".join(parts)
    digits = (phone or "").replace("wa_", "", 1)
    return f"https://wa.me/{digits}"


def crm_link(phone: str) -> str:
    """Карточка лида в CRM (браузер, вход по паролю): …/app/?lead=<ключ лида>."""
    from urllib.parse import quote
    return f"{settings.mini_app_url.rstrip('/')}/?lead={quote(phone or '', safe='')}"


def _chat_row(text: str, phone: str) -> list[list[dict]]:
    """Строка с кнопкой-ссылкой на чат WhatsApp; у Telegram-лида ссылки нет — пустой список."""
    return [] if is_tg(phone) else [[{"text": text, "url": _wa_link(phone)}]]


def _lead_name(lead: dict) -> str:
    return (lead or {}).get("whatsapp_name") or (lead or {}).get("name") or "лид"


async def _send_telegram(token: str, chat_id: str, text: str,
                         reply_markup: dict | None = None) -> bool:
    """Отправить сообщение ботом. Пустой токен/сбой — лог, НЕ бросает. True — ушло.

    reply_markup — inline-клавиатура Telegram (кнопки под сообщением), опционально.
    """
    if not token or not chat_id:
        logger.debug("Telegram не настроен (нет токена/chat_id), алерт не отправлен: %s", text[:80])
        return False
    payload: dict = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json=payload,
            )
            r.raise_for_status()
            return True
    except httpx.HTTPStatusError as e:
        # НЕ логируем исключение целиком: его текст содержит URL с токеном бота.
        # Описание ошибки из ответа Telegram (токена в нем нет) — чтобы было видно причину
        # (2026-11-27: один 400 на «разбор созвона готов» без причины в логе).
        try:
            why = str(e.response.json().get("description") or "")[:200]
        except Exception:
            why = ""
        logger.error("Telegram API вернул %s (алерт не отправлен): %s", e.response.status_code, why)
        if "chat not found" in why.lower() or "bot was blocked" in why.lower():
            await _no_llega(token, str(chat_id))
    except Exception:
        # Сетевые ошибки (таймаут/обрыв) URL с токеном не раскрывают.
        logger.exception("не смог отправить Telegram-алерт")
    return False


async def _no_llega(token: str, chat_id: str) -> None:
    """Боту «Лиды» не дойти до человека из команды (не нажал Start или заблокировал бота): разработке раз в день,
    кто это (2026-12-07: Рита неделю не получала алерты, и никто не знал). Чат разработки сам — не сообщаем (цикл)."""
    dev = (settings.tg_alerts_chat_id or "").strip()
    if token != settings.tg_manager_bot_token or not dev or chat_id == dev:
        return
    try:
        import crm_auth
        import db
        from datetime import date
        who = next((u.name for u in crm_auth.USERS.values() if str(u.tg_id) == chat_id), f"id {chat_id}")
        if not await db.claim_setting(f"no_llega:{chat_id}:{date.today().isoformat()}", "1"):
            return
        await _send_telegram(token, dev, f"🔧 {who} не получает сообщения бота «Лиды» (алерты, утренний план, вопрос "
                                         "после созвона): Telegram отвечает, что чата нет. Пусть откроет "
                                         "@matchmatch_leady_bot и нажмет Start.")
    except Exception:
        logger.exception("не смог сообщить, что сообщения не доходят до %s", chat_id)


# Тестовый номер разработки (Арина, решение 2026-10-22): все business-алерты по нему идут
# только в её личный чат TG_ALERTS_CHAT_ID, Ане — нет. Тестовые номера Ани и Милы и все
# реальные лиды — команде, как раньше. Решение по номеру в коде, без флагов в настройках.
DEV_TEST_PHONES = frozenset({"wa_79635708880"})


def _dev_phones() -> frozenset[str]:
    """Лиды самой разработки: старый тестовый номер WhatsApp и её Telegram (tg_<TG_ALERTS_CHAT_ID>)."""
    from phones import canonical_set
    dev = (settings.tg_alerts_chat_id or "").strip()
    return canonical_set(DEV_TEST_PHONES | ({f"tg_{dev}"} if dev.isdigit() else set()))


def alert_recipients(phone: str | None) -> tuple[str, ...]:
    """Кому business-алерт по лиду. Лид разработки — только её чат. Остальные (и тестовые Аня и Рита) — команде
    (TG_MANAGER_CHAT_ID) без чата разработки: владелица 2026-12-02 «сделай на всех, мне — техничку». Если в списке
    команды только разработка — ей (чтобы алерт не потерялся)."""
    from phones import canonical_phone
    dev = (settings.tg_alerts_chat_id or "").strip()
    if phone and canonical_phone(phone) in _dev_phones():
        if not dev:
            logger.warning("алерт по номеру разработки %s: нет TG_ALERTS_CHAT_ID — не шлю", phone)
            return ()
        return (dev,)
    team = settings.tg_manager_chat_ids
    # 2026-12-07 Арина: «мне тоже все приходит» — алерты по лидам снова всей команде, ей тоже (с 2026-12-02 ей
    # шла только техничка). Команды нет в настройках — разработке, чтобы алерт не потерялся
    return team or ((dev,) if dev else ())


async def _send_business_alert(text: str, reply_markup: dict | None = None, *,
                               phone: str | None = None, also_dev: bool = False) -> int:
    """Business-алерт получателям alert_recipients(phone): команде или, по номеру разработки,
    только ей. also_dev — по реальному лиду ещё и в её личный чат (оплата, готов к созвону:
    «Ане и мне», решение 2026-10-24). Каждая отправка независима (_send_telegram сама не бросает)."""
    chats = list(alert_recipients(phone))
    if phone and "/app/?lead=" not in text:
        # сразу в карточку лида (2026-11-26); лимит Telegram 4096 — длинный текст подрезаем, ссылка важнее
        text = f"{text[:3900]}\n🗂 В CRM: {crm_link(phone)}"
    # also_dev (копия разработке по оплате, «готов к созвону», решение 2026-10-24) больше не шлем: владелица
    # 2026-12-02 «мне — техничку». Параметр остался, чтобы вызовы не менять.
    # у кого в CRM включен английский — алерт и кнопки по-английски (traduccion, 2026-12-02); переводы параллельно,
    # и каждому отправка сразу, как готов его текст: русскоязычные перевод не ждут
    async def one(chat_id) -> bool:
        t, kb = await _for_chat(chat_id, text, reply_markup)
        return await _send_telegram(settings.tg_manager_bot_token, chat_id, t, kb)
    results = await asyncio.gather(*(one(c) for c in chats), return_exceptions=True)
    ok = sum(1 for r in results if r is True)
    return ok          # сколько получателей получили (список при включении проверяет, 2026-10-26)


async def _for_chat(chat_id, text: str, reply_markup: dict | None) -> tuple[str, dict | None]:
    try:
        import traduccion
        return await traduccion.for_chat(chat_id, text, reply_markup)
    except Exception:
        logger.warning("перевод алерта: сбой — шлю как есть", exc_info=True)
        return text, reply_markup


async def send_to_manager(text: str, reply_markup: dict | None = None) -> None:
    """Публичная отправка боту «Лиды» (команде) — для ответов менеджер-бота (блок 11)."""
    await _send_business_alert(text, reply_markup)


# ===== Inline-клавиатуры под алертами (действия менеджер-бота, блок 11) =====
# callback_data: 'mb:<action>:<phone>' — парсит manager_bot. ≤64 байт (phone ~15).
CB = "mb"


def _btn(text: str, action: str, phone: str) -> dict:
    return {"text": text, "callback_data": f"{CB}:{action}:{phone}"}


def lead_action_kb(phone: str) -> dict:
    """Кнопки под эскалацией 'клиент готов': общаться лично / больше не отвечать / карточка."""
    return {"inline_keyboard": [
        [_btn("✋ Общаться лично", "takeover", phone)],
        [_btn("🚫 Бот больше не пишет", "block", phone)],
        [_btn("📇 Карточка", "card", phone)],
    ]}


def vip_action_kb(phone: str) -> dict:
    """Кнопки под VIP-алертом: общаться лично / карточка (бот и так молчит)."""
    return {"inline_keyboard": [
        [_btn("✋ Общаться лично", "takeover", phone)],
        [_btn("📇 Карточка", "card", phone)],
    ]}


def block_action_kb(phone: str) -> dict:
    """Кнопки под алертом блокировки: вернуть боту (если ошибочно) / карточка."""
    return {"inline_keyboard": [
        [_btn("↩️ Вернуть боту", "release", phone)],
        [_btn("📇 Карточка", "card", phone)],
    ]}


def photo_action_kb(phone: str) -> dict:
    """Кнопки под фото на ручной проверке: одобрить / просить другое / больше не отвечать."""
    return {"inline_keyboard": [
        [_btn("✅ Одобрить фото", "photo_ok", phone)],
        [_btn("🔄 Просить другое", "photo_retry", phone)],
        [_btn("🚫 Бот больше не пишет", "photo_reject", phone)],
        [_btn("📇 Карточка", "card", phone)],
    ]}


def payment_action_kb(phone: str) -> dict:
    """Кнопки под алертом об оплате: подтвердить оплату / карточка."""
    return {"inline_keyboard": [
        [_btn("✅ Подтвердить оплату", "payment_ok", phone)],
        [_btn("📇 Карточка", "card", phone)],
    ]}


def payment_target_kb(phone: str) -> dict:
    """Уточнение за что оплата (если selected_service неоднозначен): ивент / услуга."""
    return {"inline_keyboard": [
        [_btn("🎟 Оплата за ивент", "payment_event", phone)],
        [_btn("⭐ Оплата услуги (клиент)", "payment_client", phone)],
    ]}


def videocall_action_kb(phone: str) -> dict:
    """Кнопки под алертом «звонок забронирован»: написать лиду (отправить ссылку) / карточка."""
    return {"inline_keyboard": [
        *_chat_row("💬 Написать (отправить ссылку)", phone),
        [_btn("📇 Карточка", "card", phone)],
    ]}


def card_action_kb(phone: str, is_manual: bool) -> dict:
    """Кнопки под карточкой лида: открыть переписку в WhatsApp + тумблер режима + стоп."""
    toggle = (_btn("↩️ Вернуть боту", "release", phone) if is_manual
              else _btn("✋ Общаться лично", "takeover", phone))
    return {"inline_keyboard": [
        *_chat_row("💬 Открыть переписку в WhatsApp", phone),
        [toggle],
        [_btn("🚫 Бот больше не пишет", "block", phone)],
    ]}


def _throttled(key: tuple, window_sec: int) -> bool:
    """True если по ключу уже слали в пределах окна (значит пропустить)."""
    try:
        now = asyncio.get_running_loop().time()
    except RuntimeError:
        return False
    last = _last_sent.get(key)
    if last is not None and (now - last) < window_sec:
        return True
    # Периодическая чистка устаревших записей, чтобы словарь не рос весь аптайм
    # (ключ включает phone — уникальных лидов много). Дёшево при редком превышении.
    if len(_last_sent) > 2000:
        for k, ts in list(_last_sent.items()):
            if now - ts >= window_sec:
                del _last_sent[k]
    _last_sent[key] = now
    return False


# ===== Business (бот «Лиды») =====

async def notify_escalation(lead: dict, reason: str, last_msg: str) -> None:
    """Эскалация: бот ответил, но нужен человек. reason — название сценария или фолбэк."""
    stage = funnel.stage_label((lead or {}).get("funnel_stage"))
    reason_line = f"Стадия: {stage} → {reason}" if reason else f"Стадия: {stage}"
    text = (
        "🤍 Клиент готов к следующему шагу\n"
        f"{_lead_name(lead)}\n"
        f"{reason_line}\n"
        f'Последнее сообщение: "{last_msg}"\n'
        "⚠️ Бот уже замолчал, просто напиши лиду\n"
        f"👉 Написать: {_wa_link((lead or {}).get('phone', ''), lead)}"
    )
    phone = (lead or {}).get("phone", "")
    await _send_business_alert(text, lead_action_kb(phone) if phone else None, phone=(lead or {}).get("phone"))


_SILENT_SENT: dict[tuple[str, str], float] = {}
SILENT_DEDUP_SEC = 600


async def notify_bot_silent(lead: dict, last_msg: str, cause: str,
                            detail: str | None = None) -> None:
    """Бот промолчал (режим ответов по базе знаний): простым текстом, без технических слов.
    cause — одна фраза причины, detail — что не прошло проверку (коротко). Тот же лид и та же
    причина в течение 10 минут — второй алерт не шлём (раунд 2026-10-24)."""
    import time
    phone = (lead or {}).get("phone", "")
    key = (phone, cause)
    now = time.monotonic()
    if phone and now - _SILENT_SENT.get(key, -1e9) < SILENT_DEDUP_SEC:
        logger.info("алерт «бот промолчал» по %s уже был за 10 минут (%s) — не дублирую", phone, cause)
        return
    _SILENT_SENT[key] = now
    number = phone.replace("wa_", "+", 1) if phone else ""
    lines = ["⚠️ Бот промолчал, ответь лиду сам",
             f"{_lead_name(lead)} {number}".strip(),
             f"Последнее сообщение: «{(last_msg or '').strip()[:300]}»",
             f"Причина: {cause}"]
    if detail:
        lines.append(f"Что не прошло проверку: {detail.strip()[:200]}")
    if phone:
        lines.append(f"👉 Написать: {_wa_link(phone, lead)}")
    await _send_business_alert("\n".join(lines), lead_action_kb(phone) if phone else None,
                               phone=phone)


async def notify_vip(lead: dict) -> None:
    """VIP/клиент из whitelist написал — бот молчит, отвечает Аня лично."""
    text = (
        "🤍 Написал клиент из списка\n"
        f"{_lead_name(lead)}\n"
        f"👉 Открыть чат: {_wa_link((lead or {}).get('phone', ''), lead)}"
    )
    phone = (lead or {}).get("phone", "")
    await _send_business_alert(text, vip_action_kb(phone) if phone else None, phone=(lead or {}).get("phone"))


_ENGLISH_SENT: dict[str, float] = {}
ENGLISH_REPEAT_SEC = 3 * 3600


def _english_clock() -> float:
    """Часы для троттлинга английского алерта (отдельной функцией — подменяется в тестах)."""
    import time
    return time.monotonic()


async def notify_placeholder(phone: str, textos: list[str]) -> None:
    """Метка в квадратных скобках не подставилась: сообщение лиду не ушло как есть (2026-10-26)."""
    text = ("⚠️ Бот не отправил сообщение с незаполненной меткой (лиду ушло без нее). Проверь чат и настройки ивента\n"
            + "\n".join(f"• {t[:200]}" for t in textos[:3]))
    kb = {"inline_keyboard": [[_btn("📇 Карточка", "card", phone)]]} if phone else None
    await _send_business_alert(text, kb, phone=phone, also_dev=True)


async def notify_low_income(lead: dict, last_msg: str, profesion: str) -> None:
    """Низкооплачиваемая профессия (решение владелицы 2026-10-26): бот отключился, Ане и Арине, кнопка «Карточка»."""
    phone = (lead or {}).get("phone", "")
    text = (f"Бот отключился: у лида низкооплачиваемая профессия ({profesion}), скорее всего не потянет. Посмотри сама\n"
            f"{_lead_name(lead)}\n"
            f"Сообщение: «{(last_msg or '').strip()[:200]}»")
    kb = {"inline_keyboard": [[_btn("📇 Карточка", "card", phone)]]} if phone else None
    await _send_business_alert(text, kb, phone=phone, also_dev=True)


async def notify_english_lead(lead: dict, last_msg: str, idioma: str = "английский") -> None:
    """Лид пишет по-английски — бот молчит, лид в ручном режиме, отвечает Аня (решение владелицы
    2026-09-15, 2026-10-24 — вся воронка). Первый алерт на лида уходит всегда; повторный (лид уже
    в ручном режиме или алерт по нему уже уходил) — не чаще раза в 3 часа (решение владелицы
    2026-10-24). Память в процессе: после рестарта первый алерт уйдёт снова."""
    phone = (lead or {}).get("phone", "")
    now = _english_clock()
    if phone and now - _ENGLISH_SENT.get(phone, -1e9) < ENGLISH_REPEAT_SEC:
        logger.info("алерт «пишет по-английски» по %s уже был за 3 часа — не дублирую", phone)
        return
    _ENGLISH_SENT[phone] = now
    number = phone.replace("wa_", "+", 1) if phone else ""
    lines = ["🇬🇧 Лид пишет по-английски, ответь сама" if idioma == "английский"
             else f"🌐 Лид пишет не по-испански ({idioma}), ответь сама",
             f"{_lead_name(lead)} {number}".strip(),
             f"Сообщение: «{(last_msg or '').strip()[:300]}»"]
    if phone:
        lines.append(f"👉 Открыть чат: {_wa_link(phone, lead)}")
    await _send_business_alert("\n".join(lines), vip_action_kb(phone) if phone else None, phone=phone)


async def notify_guest_list_issue(lead: dict, tab: str, reason: str) -> None:
    """Гость оплатил ивент, но бот не смог вписать его в лист — Аня вписывает вручную."""
    why = {
        "no_tab": f"вкладки «{tab}» нет в книге (агентство ещё не создала лист)",
        "no_slot": f"во вкладке «{tab}» нет свободных слотов",
        "bad_layout": f"во вкладке «{tab}» не найден заголовок Men (неожиданный макет)",
        "no_setting": "не задана вкладка гостевого списка — укажи в настройках ивента (CRM)",
        "no_data": "нет данных гостя для записи",
        "error": f"ошибка записи во вкладку «{tab}»",
    }.get(reason, reason)
    text = (
        "📝 Гость не попал в лист ивента\n"
        f"Причина: {why}\n"
        f"Гость: {_lead_name(lead)}\n"
        f"👉 Впиши вручную: {_wa_link((lead or {}).get('phone', ''), lead)}"
    )
    await _send_business_alert(text, phone=(lead or {}).get("phone"))


async def notify_block(lead: dict, reason: str) -> None:
    """Бот прекратил диалог с лидом (escort/агрессия/casual/фото) — Аня в курсе."""
    text = (
        "🔕 Бот прекратил диалог\n"
        f"Причина: {reason}\n"
        f"Лид: {_lead_name(lead)}\n"
        f"👉 Посмотреть переписку: {_wa_link((lead or {}).get('phone', ''), lead)}"
    )
    phone = (lead or {}).get("phone", "")
    await _send_business_alert(text, block_action_kb(phone) if phone else None, phone=(lead or {}).get("phone"))


async def notify_photo_review(lead: dict, reason: str) -> None:
    """Фото на ручной проверке — Аня решает кнопками (одобрить/другое/больше не отвечать)."""
    text = (
        "📸 Фото на ручной проверке\n"
        f"Лид: {_lead_name(lead)}\n"
        f"Vision: {reason}\n"
        f"👉 Открыть чат: {_wa_link((lead or {}).get('phone', ''), lead)}"
    )
    phone = (lead or {}).get("phone", "")
    await _send_business_alert(text, photo_action_kb(phone) if phone else None, phone=(lead or {}).get("phone"))


async def notify_manual_inbound(lead: dict, text: str) -> None:
    """Лид написал в чат, который ведет человек: бот молчит, а в Telegram человек этого сообщения не видит (лид пишет
    боту) — алерт с текстом и кнопкой «Вернуть боту» (Рита 2026-12-07: «how/where am I alerted that I need to answer?»)."""
    phone = (lead or {}).get("phone", "")
    body = (
        "💬 Лид написал, отвечаешь ты (бот в этом чате молчит)\n"
        f"Лид: {_lead_name(lead)}\n"
        f"Сообщение: «{(text or '').strip()[:500]}»"
    )
    await _send_business_alert(body, card_action_kb(phone, is_manual=True) if phone else None, phone=phone)


async def notify_payment(lead: dict, posible: bool = False, detalle: str | None = None) -> None:
    """Лид сообщил об оплате — Аня подтверждает вручную кнопкой (блок 13). posible — чек
    (фото, документ, «te mando el comprobante») после ссылки на билет: «Возможно, оплатил».
    Ане и Арине (2026-10-24)."""
    head = "💰 Возможно, лид оплатил, проверь" if posible else "💰 Лид сообщил об оплате"
    text = (
        f"{head}\n"
        f"{_lead_name(lead)}\n"
        + (f"{detalle}\n" if detalle else "")
        + f"👉 Проверь и подтверди: {_wa_link((lead or {}).get('phone', ''), lead)}"
    )
    phone = (lead or {}).get("phone", "")
    await _send_business_alert(text, payment_action_kb(phone) if phone else None,
                               phone=(lead or {}).get("phone"), also_dev=True)


async def notify_partial_answer(lead: dict, last_msg: str, preguntas: list[str]) -> None:
    """Бот ответил лиду не на все вопросы (на часть фактов нет) — Ане список неотвеченных."""
    phone = (lead or {}).get("phone", "")
    lista = "\n".join(f"• {q}" for q in preguntas if q)
    text = (
        "ℹ️ Бот ответил не на всё\n"
        f"{_lead_name(lead)}\n"
        f"Сообщение: «{(last_msg or '')[:200]}»\n"
        f"Без ответа (нет проверенных фактов):\n{lista}\n"
        f"👉 {_wa_link(phone, lead)}"
    )
    await _send_business_alert(text, lead_action_kb(phone) if phone else None, phone=phone)


async def notify_guest_paid(lead: dict, last_msg: str) -> None:
    """Оплативший гость ивента написал, бот молчит (решение владелицы 2026-10-26) — тихое
    уведомление Ане и Арине, ручной режим не ставится. Частоту держит main (раз в 3 часа)."""
    phone = (lead or {}).get("phone", "")
    text = (
        "ℹ️ Купил билет на ивент и написал, бот молчит. Ответь ему сам(а)\n"
        f"{_lead_name(lead)}\n"
        f"Сообщение: «{(last_msg or '').strip()[:200]}»\n"
        f"👉 {_wa_link(phone, lead)}"
    )
    await _send_business_alert(text, lead_action_kb(phone) if phone else None, phone=phone, also_dev=True)


async def notify_reembolso(lead: dict, last_msg: str) -> None:
    """Лид просит возврат — бот ответил её фразой №42 и замолчал (ручной режим). Ане и Арине
    (решение владелицы 2026-10-26), причина «возврат»."""
    phone = (lead or {}).get("phone", "")
    text = (
        "💸 Возврат\n"
        f"{_lead_name(lead)}\n"
        f"Стадия: {funnel.stage_label((lead or {}).get('funnel_stage'))}\n"
        f"Сообщение: «{(last_msg or '').strip()[:300]}»\n"
        "⚠️ Бот ответил «Déjame revisar tu caso…» и замолчал: дальше ты\n"
        f"👉 {_wa_link(phone, lead)}"
    )
    await _send_business_alert(text, lead_action_kb(phone) if phone else None, phone=phone, also_dev=True)


def red_url(red: str) -> str | None:
    """Ссылка на профиль: «@ник» — Instagram (его и предлагают вместо фото), ссылка — как есть."""
    r = (red or "").strip()
    if re.fullmatch(r"@[A-Za-z0-9_.]{2,30}", r):
        return f"https://instagram.com/{r[1:]}"
    if re.match(r"(?:https?://)?(?:www\.)?(?:instagram\.com|facebook\.com|fb\.com|tiktok\.com)/\S+$", r, re.IGNORECASE):
        return r if r.lower().startswith("http") else "https://" + r
    return None


def red_social_kb(phone: str, red: str) -> dict:
    """Кнопки под «вместо фото прислал соцсеть»: открыть профиль / подходит / попросить фото / не писать / карточка."""
    url = red_url(red)
    return {"inline_keyboard": [
        *([[{"text": "🔗 Открыть профиль", "url": url}]] if url else []),
        [_btn("✅ Подходит, бот продолжает", "red_ok", phone)],
        [_btn("📸 Попросить фото", "red_foto", phone)],
        [_btn("🚫 Бот больше не пишет", "block", phone)],
        [_btn("📇 Карточка", "card", phone)],
    ]}


async def notify_red_social(lead: dict, red: str, espera: bool = True, horas: int | None = None) -> None:
    """Лид прислал свою соцсеть вместо фото. С 2026-11-27 бот её сам не засчитывает («инст надо подтвердить сначала
    человеку, чтобы продолжать»): бот ждёт одобрения, решает Аня кнопками (actions.aprobar_red / pedir_foto_tras_red).
    espera=False — отметка ожидания не записалась (сбой БД): ожидание не обещаем, кнопок решения нет.
    horas — напоминание планировщика: лид ждёт уже столько часов, кнопки те же."""
    phone = (lead or {}).get("phone", "")
    perfil = " · ".join(str(x) for x in ((lead or {}).get("age"), (lead or {}).get("profession"),
                                         (lead or {}).get("city")) if x)
    head = (f"⏰ Уже {horas} ч ждет одобрения. Вместо фото прислал соцсеть: {red}" if horas
            else f"📸 Вместо фото прислал соцсеть: {red}")
    lines = [head, _lead_name(lead) + (f" · {perfil}" if perfil else "")]
    if espera:
        lines.append("Бот ждет одобрения. Посмотри профиль: если подходит, нажми «Подходит», и бот продолжит "
                     "переписку. Если нет, «Попросить фото».")
        kb = red_social_kb(phone, red) if phone else None
    else:
        lines.append("⚠️ Сбой: бот не смог встать на ожидание и на следующее сообщение ответит сам, фото не засчитано. "
                     "Если профиль подходит, напиши ему сама.")
        url = red_url(red)
        kb = {"inline_keyboard": [*([[{"text": "🔗 Открыть профиль", "url": url}]] if url else []),
                                  [_btn("📇 Карточка", "card", phone)]]} if phone else None
    if phone:
        lines.append(f"👉 {_wa_link(phone, lead)}")
    await _send_business_alert("\n".join(lines), kb, phone=phone)


async def notify_separado(lead: dict, estado: str) -> None:
    """Лид написал «separado» / «divorciado» (2026-11-01): бот считает не в браке и идёт дальше, Ане — пометка."""
    phone = (lead or {}).get("phone", "")
    lines = [f"💍 Написал, что {estado}: бот считает не в браке, разговор идёт дальше", _lead_name(lead)]
    if phone:
        lines.append(f"👉 {_wa_link(phone, lead)}")
    await _send_business_alert("\n".join(lines), lead_action_kb(phone) if phone else None, phone=phone)


async def notify_muchas_sin_respuesta(lead: dict, last_msg: str, n: int) -> None:
    """Лид подряд задал несколько вопросов без ответа в фактах (решение владелицы 2026-11-03): бот отвечает коротко,
    Ане — подключиться. Без тишины."""
    phone = (lead or {}).get("phone", "")
    lines = [f"🙋 Много вопросов без ответа подряд ({n}), подключись", _lead_name(lead),
             f"Последний: «{(last_msg or '').strip()[:300]}»", "Бот ответил коротко и продолжает"]
    if phone:
        lines.append(f"👉 {_wa_link(phone, lead)}")
    await _send_business_alert("\n".join(lines), lead_action_kb(phone) if phone else None, phone=phone)


async def notify_tercero(lead: dict, last_msg: str) -> None:
    """За клиента пишет ассистент или родственник (решение владелицы 2026-11-03): бот общается как с лидом, Ане — пометка."""
    phone = (lead or {}).get("phone", "")
    lines = ["👥 Пишет ассистент или родственник клиента: бот общается как с лидом, данные и фото — клиента",
             _lead_name(lead), f"Сообщение: «{(last_msg or '').strip()[:200]}»"]
    if phone:
        lines.append(f"👉 {_wa_link(phone, lead)}")
    await _send_business_alert("\n".join(lines), lead_action_kb(phone) if phone else None, phone=phone)


async def notify_feedback(lead: dict, texto: str, *, encuesta: bool) -> None:
    """Отзыв после ивента — Ане сразу: без опроса всегда, ответ на опрос — если в нём вопрос, жалоба или просьба
    (остальное — в сводке раз в день, 2026-11-03). Бот лиду не отвечает."""
    phone = (lead or {}).get("phone", "")
    head = ("📝 Отзыв после ивента (ответ на опрос): есть вопрос, жалоба или просьба" if encuesta
            else "📝 Отзыв после ивента")
    lines = [f"{head}. Бот не отвечает, записал в заметки лида", _lead_name(lead), f"«{(texto or '').strip()[:500]}»"]
    if phone:
        lines.append(f"👉 {_wa_link(phone, lead)}")
    await _send_business_alert("\n".join(lines), lead_action_kb(phone) if phone else None, phone=phone)


async def notify_feedback_digest(items: list[dict]) -> int:
    """Сводка отзывов после ивента за сутки (2026-11-03): имя и текст, без телефонов; карточки — кнопками."""
    if not items:
        return 0
    lines = [f"📝 Отзывы после ивента за сутки: {len(items)}"]
    rows = []
    for i, it in enumerate(items[:30], 1):
        lines.append(f"{i}. {it.get('nombre') or 'лид'}: «{(it.get('texto') or '').strip()[:300]}»"
                     + (" (бот ответил и позвал на звонок)" if it.get("gracias") else ""))
        if len(rows) < 10 and it.get("phone"):
            rows.append([_btn(f"📇 Карточка {i}", "card", it["phone"])])
    if len(items) > 30:
        lines.append(f"… и ещё {len(items) - 30}: в мини-CRM, в заметках лидов")
    return await _send_business_alert("\n".join(lines), {"inline_keyboard": rows} if rows else None)


def encuesta_kb(event_date: str, invitados: list[dict]) -> dict:
    """Кнопки списка опроса: убрать гостя (не пришёл) и подтвердить всех. callback ≤ 64 байт."""
    rows = [[_btn(f"❌ {(g.get('nombre') or 'гость')[:20]} не пришёл", "enc_no", g["phone"])] for g in invitados[:40]]
    rows.append([_btn("✅ Подтвердить список", "enc_ok", event_date)])
    return {"inline_keyboard": rows}


_MES_RU = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
           "ноября", "декабря")


async def notify_encuesta_lista(event_date: str, invitados: list[dict]) -> int:
    """Накануне ивента в 18:00 (Мехико): кому завтра после ивента уйдёт опрос. Аня убирает не пришедших и подтверждает."""
    try:
        d = date.fromisoformat(event_date)
        ev, env = f"{d.day} {_MES_RU[d.month - 1]}", f"{(d + timedelta(days=1)).day} {_MES_RU[(d + timedelta(days=1)).month - 1]}"
    except ValueError:
        ev, env = event_date, "на следующий день после ивента"
    lines = [f"📋 Опрос после ивента {ev}: уйдет {env} в 12:00 (Мехико) этим гостям ({len(invitados)}).",
             "После ивента убери тех, кто не пришел, и нажми «Подтвердить список». Без подтверждения опрос не уйдет."]
    lines += [f"{i}. {g.get('nombre') or 'гость'}" for i, g in enumerate(invitados, 1)]
    return await _send_business_alert("\n".join(lines), encuesta_kb(event_date, invitados))


async def notify_agenda_alerta(lead: dict, motivo: str, oferta: str | None = None) -> None:
    """Слот предложен без календаря или по окнам по умолчанию — Ане и Арине проверить вручную
    (решение 2026-10-26)."""
    phone = (lead or {}).get("phone", "")
    lines = [f"📅 {motivo}", _lead_name(lead)]
    if oferta:
        lines.append(f"Бот предложил: «{oferta[:160]}»")
    if phone:
        lines.append(f"👉 {_wa_link(phone, lead)}")
    await _send_business_alert("\n".join(lines), lead_action_kb(phone) if phone else None,
                               phone=phone, also_dev=True)


# Подсказка к звонку (владелица 2026-12-10): лид выбрал и ивент, и подбор. Деньги в подборе, ивент — ступенька ниже
CONSEJO_AMBOS = "💡 Интересует и ивент, и подбор. На звонке начни с подбора. Если к подбору не готов, предложи ближайший ивент"


def consejo_llamada(lead: dict | None) -> str:
    """Строка-подсказка для алертов о звонке или пустая строка."""
    return CONSEJO_AMBOS if (lead or {}).get("interest") == "both" else ""


async def notify_call_ready(lead: dict, last_msg: str, nombre: str | None = None,
                            email: str | None = None, cuando: str | None = None, evento: bool = False,
                            asignado: str | None = None, meet: str | None = None) -> None:
    """Лид дал имя и почту для звонка. Ане и Арине. cuando — бот уже записал его на звонок
    (agenda, 2026-10-26): «📞 Лид записан на …», Аня шлёт ссылку. Без записи — как раньше
    (2026-10-24): время и приглашение делает Аня."""
    phone = (lead or {}).get("phone", "")
    digits = "+" + phone[3:] if phone.startswith("wa_") else phone
    if cuando and meet:
        # ссылка Meet уже ушла лиду (2026-10-27)
        head = (f"📞 {'Ивент: л' if evento else 'Л'}ид записан на звонок {cuando}"
                + (f" (30 мин в календаре, ведёт {asignado or 'Рита'})" if evento else "") + f". Ссылка Meet ушла лиду: {meet}\n")
        tail = f"👉 Открыть чат: {_wa_link(phone, lead)}"
    elif cuando and evento:
        # звонок перед ивентом (2026-10-27): в календаре 30 минут (2026-12-02), ведёт Рита; в календаре — mm_tipo=evento в приватных свойствах
        head = f"📞 Ивент: лид записан на звонок {cuando} (30 мин в календаре, ведёт {asignado or 'Рита'}). Отправь ему ссылку на звонок\n"
        tail = f"👉 Открыть чат: {_wa_link(phone, lead)}"
    elif cuando:
        head = f"📞 Лид записан на {cuando}. Отправь ему ссылку на звонок\n"
        tail = f"👉 Открыть чат: {_wa_link(phone, lead)}"
    else:
        head = "📞 Лид готов к созвону\n⏰ Ответь лиду, он ждёт времени звонка\n"
        tail = f"👉 Назначь время и пришли приглашение: {_wa_link(phone, lead)}"
    text = (
        head +
        f"Имя: {nombre or _lead_name(lead)}\n"
        f"Email: {email or 'не дал'}\n"
        f"Номер: {digits}\n"
        f"Последнее сообщение: «{(last_msg or '')[:200]}»\n"
        + (consejo_llamada(lead) + "\n" if consejo_llamada(lead) and not evento else "")   # звонок по ивенту — без
        + tail
    )
    await _send_business_alert(text, lead_action_kb(phone) if phone else None,
                               phone=phone, also_dev=True)


async def notify_call_request(lead: dict, last_msg: str, manual_ok: bool = True) -> None:
    """Лид просит позвонить вместо переписки — бот перевёл чат в ручной режим и молчит,
    лиду ничего не отправлено. НЕ opt-out: лид не отказался, Аня звонит.
    manual_ok=False — ручной режим поставить не удалось: просим Аню нажать «Общаться лично»."""
    phone = (lead or {}).get("phone", "")
    status = ("⚠️ Чат в ручном режиме, бот лиду ничего не отправил" if manual_ok else
              "❗️ Ручной режим НЕ включился (сбой) — нажми «Общаться лично», иначе бот ответит лиду")
    text = (
        "📞 Лид просит позвонить\n"
        f"{_lead_name(lead)} · {_wa_link(phone, lead)}\n"
        f'Последнее сообщение: "{last_msg}"\n'
        f"{status}"
    )
    await _send_business_alert(text, vip_action_kb(phone) if phone else None, phone=(lead or {}).get("phone"))


async def notify_companion_question(lead: dict, last_msg: str, manual_ok: bool = True) -> None:
    """Лид спрашивает про спутника (друг, девушка, пара, группа, цена на двоих) — бот это
    не обсуждает: чат в ручном режиме, лиду ничего не отправлено, отвечает Аня."""
    phone = (lead or {}).get("phone", "")
    status = ("⚠️ Чат в ручном режиме, бот лиду ничего не отправил" if manual_ok else
              "❗️ Ручной режим НЕ включился (сбой) — нажми «Общаться лично», иначе бот ответит лиду")
    text = (
        "👥 Лид спрашивает про спутника (друг, пара, группа)\n"
        f"{_lead_name(lead)} · {_wa_link(phone, lead)}\n"
        f'Последнее сообщение: "{last_msg}"\n'
        f"{status}"
    )
    await _send_business_alert(text, vip_action_kb(phone) if phone else None, phone=(lead or {}).get("phone"))


async def notify_optout(lead: dict) -> None:
    """Лид сам попросил не писать (opt-out) — бот замолчал навсегда. Аня в курсе; если
    это ошибка (ложное срабатывание) — может вернуть боту кнопкой."""
    text = (
        "🛑 Лид отписался (opt-out)\n"
        f"{_lead_name(lead)}\n"
        "Больше не пишем этому номеру. Если это ошибка — «Вернуть боту».\n"
        f"👉 Чат: {_wa_link((lead or {}).get('phone', ''), lead)}"
    )
    phone = (lead or {}).get("phone", "")
    await _send_business_alert(text, block_action_kb(phone) if phone else None, phone=(lead or {}).get("phone"))


async def notify_videocall_booked(lead: dict, when_text: str, assignee: str | None = None) -> None:
    """Бот сам забронировал видеозвонок (создал событие в календаре) — назначенная
    (Аня/Мила/Рита, распределение по слотам) отправляет лиду ссылку на звонок вручную
    (бот Meet-ссылку не генерит)."""
    text = (
        "📅 Звонок забронирован ботом\n"
        f"{_lead_name(lead)}\n"
        f"🕐 {when_text}\n"
        + (f"👤 Ведёт: {assignee}\n" if assignee else "")
        + (consejo_llamada(lead) + "\n" if consejo_llamada(lead) else "")
        + "⚠️ Отправь лиду ссылку на видеозвонок\n"
        f"👉 Написать: {_wa_link((lead or {}).get('phone', ''), lead)}"
    )
    phone = (lead or {}).get("phone", "")
    await _send_business_alert(text, videocall_action_kb(phone) if phone else None, phone=(lead or {}).get("phone"))


_CONFIRM_TITULO = {
    "confirmo": "✅ Подтвердил звонок",
    "cambiar": "🕐 Просит перенести звонок — бот предлагает другое время",
    "cancelar": "❌ Отменил звонок",
    "sin_respuesta": "⚠️ Не подтвердил звонок (до звонка меньше часа). Звонок не отменён",
}


async def _confirm_recipients(phone: str | None) -> tuple[str, ...]:
    """Подтверждение звонка — как остальные алерты: команде, лид разработки — только ей. Было: любой тестер — только
    разработке («на тестах только мне», 2026-11-26); владелица 2026-12-02: Аня и Рита тестируют как лиды и видят
    всё сами, «мне — техничку»."""
    return alert_recipients(phone)


async def notify_call_confirm(lead: dict, accion: str, call_at=None, *, manual: bool = False,
                              calendario_ok: bool = True) -> int:
    """Ответ лида на утреннее напоминание о звонке (confirmacion.py) или его отсутствие."""
    from zoneinfo import ZoneInfo
    extra = (lead or {}).get("extra_data") if isinstance((lead or {}).get("extra_data"), dict) else {}
    when = call_at.astimezone(ZoneInfo("America/Mexico_City")).strftime("%d.%m %H:%M") if call_at else "?"
    lines = [_CONFIRM_TITULO.get(accion, accion), _lead_name(lead), f"🕐 {when} (CDMX)"]
    if extra.get("videocall_assignee"):
        lines.append(f"👤 Ведёт: {extra['videocall_assignee']}")
    if manual and accion == "cambiar":
        # ручной режим: перенос делает человек (бот только спросил лида, когда удобно)
        lines[0] = "🕐 Просит перенести звонок"
        lines.append("✋ Чат ведет человек: бот спросил лида, когда ему удобно. Перенеси звонок сама")
    elif manual:
        lines.append("✋ Ручной режим: бот лиду не ответил и звонок не трогал")
    elif accion == "cancelar":
        lines.append("Из календаря убрано" if calendario_ok else "⚠️ Из календаря НЕ убралось — убери руками")
    if accion == "confirmo" and consejo_llamada(lead):
        lines.append(consejo_llamada(lead))
    lines.append(f"👉 Написать: {_wa_link((lead or {}).get('phone', ''), lead)}")
    text = "\n".join(lines)
    ok = 0
    for chat_id in await _confirm_recipients((lead or {}).get("phone")):
        t, _ = await _for_chat(chat_id, text, None)      # EN в CRM — по-английски (2026-12-10: раньше мимо перевода)
        if await _send_telegram(settings.tg_manager_bot_token, chat_id, t):
            ok += 1
    return ok


async def notify_call_analysis(lead: dict, brief: str, suggested: str) -> int:
    """Разбор записи созвона готов (calls.py, CRM 2026-11-26): команде, как остальные алерты по лиду;
    лид-тестер — только в чат разработки (как подтверждение звонка). Вернуть, скольким ушло."""
    phone = (lead or {}).get("phone") or ""
    text = f"📞 Разбор созвона готов: {_lead_name(lead)}\n{brief}\nИтог по разбору: {suggested}"
    kb = {"inline_keyboard": [[_btn("📇 Карточка", "card", phone)]]} if phone else None
    ok = 0
    for chat_id in await _confirm_recipients(phone or None):
        t, k = await _for_chat(chat_id, text, kb)        # EN в CRM — по-английски (2026-12-10)
        if await _send_telegram(settings.tg_manager_bot_token, chat_id, t, k):
            ok += 1
    return ok


async def notify_admins(text: str, exclude_id: int | None = None) -> None:
    """Сообщение в личку всем админам менеджер-бота (TG_MANAGER_ADMIN_IDS), кроме exclude_id.
    Для управления ботом (пауза/включение) и сводки «пауза». Сбой к одному не мешает другим."""
    async def one(admin_id: int) -> None:
        t, _ = await _for_chat(admin_id, text, None)     # Рита — админ, у нее EN (2026-12-10); перевод не задерживает других
        await _send_telegram(settings.tg_manager_bot_token, str(admin_id), t)
    await asyncio.gather(*(one(a) for a in sorted(settings.manager_admin_ids) if a != exclude_id),
                         return_exceptions=True)


async def notify_calendar_change(lead: dict, new_start) -> None:
    """Звонок изменили прямо в Google Календаре (calsync): CRM уже обновлена, лиду бот ничего не писал."""
    from agenda import CDMX
    phone = (lead or {}).get("phone", "")
    if new_start is None:
        head = "🗓 Событие звонка не нашлось в календаре, в CRM звонок снят"
    else:
        head = f"🗓 Звонок перенесли в календаре на {new_start.astimezone(CDMX).strftime('%d.%m %H:%M')} (Мехико), в CRM обновлено"
    lines = [head, _lead_name(lead), "Лиду бот ничего не писал: предупреди его сама"]
    await _send_business_alert("\n".join(lines), lead_action_kb(phone) if phone else None, phone=phone)


async def send_personal(tg_id: int, text: str) -> bool:
    """В личный чат человека из команды ботом «Лиды» (утренняя сводка, digest.py). True — дошло.
    EN в CRM — по-английски (traduccion, 2026-12-02)."""
    t, _ = await _for_chat(tg_id, text, None)
    return await _send_telegram(settings.tg_manager_bot_token, str(tg_id), t)


async def send_dev(text: str, reply_markup: dict | None = None) -> bool:
    """В личный чат разработки (TG_ALERTS_CHAT_ID) ботом «Лиды», с кнопками; Ане — нет. True — дошло."""
    chat_id = (settings.tg_alerts_chat_id or "").strip()
    if not chat_id:
        logger.warning("send_dev: нет TG_ALERTS_CHAT_ID — не шлю: %s", text[:80])
        return False
    return await _send_telegram(settings.tg_manager_bot_token, chat_id, text, reply_markup)


async def notify_dev(text: str) -> None:
    """Только в личный чат разработки (TG_ALERTS_CHAT_ID) ботом «Лиды», Ане — нет.
    Для сводки «пауза» (решение Арины 2026-10-23: Ане пока не слать, слишком часто)."""
    chat_id = (settings.tg_alerts_chat_id or "").strip()
    if not chat_id:
        logger.warning("notify_dev: нет TG_ALERTS_CHAT_ID — не шлю: %s", text[:80])
        return
    await _send_telegram(settings.tg_manager_bot_token, chat_id, text)


# ===== Technical (бот «Ошибки») =====

async def notify_tg_closed(user_id: int, name: str, text: str, skipped: int = 0) -> None:
    """Telegram-боту для лидов написал не тестер, а бот пока закрыт: ему никто не ответит.

    В чат ошибок (разработке), один раз на человека (дедуп — у вызывающего). Не бросает."""
    lines = ["🔒 Новому Telegram-боту написал человек не из тестеров — бот ему НЕ отвечает "
             "(бот пока только для тестеров).",
             f"Кто: {name or 'без имени'} (id {user_id})"]
    if text:
        lines.append(f"Текст: {text[:300]}")
    if skipped:
        lines.append(f"(и ещё {skipped} чел. без алерта — лимит алертов в час)")
    lines.append("Если это тестер — добавь id в TG_LEAD_TESTERS на сервере.")
    await _send_telegram(settings.tg_alerts_bot_token, settings.tg_alerts_chat_id, "\n".join(lines))


OPENAI_QUOTA_THROTTLE_SEC = 30 * 60


async def notify_openai_quota() -> None:
    """У OpenAI кончились деньги (429 insufficient_quota) — бот не может отвечать. Не чаще раза в 30 мин."""
    if _throttled(("openai_quota",), OPENAI_QUOTA_THROTTLE_SEC):
        return
    await _send_telegram(settings.tg_alerts_bot_token, settings.tg_alerts_chat_id,
                         "💸 У OpenAI кончились деньги на счёте — бот сейчас НЕ отвечает лидам.\n"
                         "Пополни баланс: platform.openai.com → Settings → Billing "
                         "(лучше включить auto-recharge).")


async def notify_tech_report(text: str) -> None:
    """Ежедневная техсводка админам (расход, сроки фактов). Лидам ничего не уходит."""
    await _send_telegram(settings.tg_alerts_bot_token, settings.tg_alerts_chat_id, text)


async def notify_error(where: str, error: str, phone: str | None = None) -> None:
    """Рантайм-ошибка. Throttle 5 мин на (where, phone) — защита от шторма."""
    if _throttled(("error", where, phone), TECH_THROTTLE_SEC):
        logger.debug("technical-алерт throttled: %s / %s", where, phone)
        return
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    lines = [f"🔧 Ошибка: {where}"]
    if phone:
        lines.append(f"Лид: {phone}")
    lines.append(f"Время: {ts} UTC")
    lines.append(error)
    await _send_telegram(settings.tg_alerts_bot_token, settings.tg_alerts_chat_id, "\n".join(lines))
