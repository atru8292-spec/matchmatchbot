"""Слой доступа к БД (Supabase Postgres) на asyncpg.

Все запросы параметризованные ($1,$2...). Имена колонок в динамических
UPDATE/UPSERT берутся только из whitelist LEAD_COLUMNS — защита от инъекции
в имя колонки (значения и так идут параметрами).

Пул создаётся один раз через init_pool() (FastAPI lifespan), не коннект-на-запрос.
Подключение — по DSN из .env (Session pooler Supabase, порт 5432, sslmode=require).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import asyncpg
from asyncpg.exceptions import UniqueViolationError

import funnel
from config import settings
from phones import canonical_phone, is_tg, phone_variants, sql_canonical

logger = logging.getLogger("matchmatch.db")

# Глобальный пул. None до init_pool() и после close_pool().
_pool: asyncpg.Pool | None = None
# Защита от гонки при конкурентном init_pool() (создать пул ровно один раз).
_pool_lock = asyncio.Lock()

# Колонки leads, которые разрешено писать через upsert_lead/update_lead_fields.
# Из DB_SCHEMA.md, исключены: id, phone (ключ), created_at, updated_at (служебные).
LEAD_COLUMNS: frozenset[str] = frozenset({
    "name", "whatsapp_name", "source", "status", "interest", "age", "profession",
    "is_single", "city", "country", "tags", "mode", "do_not_contact",
    "escalate_reason", "next_followup_at", "followup_sent_count", "manual_until",
    "last_inbound_at", "last_ai_message_at", "last_human_message_at",
    "last_message_at", "last_intent", "calendar_link", "notes", "budget_signal",
    "objection_count", "last_objection_type", "source_campaign", "funnel_stage",
    "imported_at", "import_batch_id", "extra_data", "photo_received",
    "escort_mention_count", "last_name", "email", "date_of_birth",
    "marital_status", "business_link", "desired_partner_age", "selected_service",
    "invitation_sent_at", "videocall_at", "videocall_reminded_at",
    "videocall_event_id",
})


# ===== Управление пулом =====

async def _init_connection(conn: asyncpg.Connection) -> None:
    """Настройка каждого соединения в пуле: jsonb/json как dict (а не str)."""
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog",
    )
    await conn.set_type_codec(
        "json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog",
    )


async def init_pool() -> None:
    """Создать глобальный пул. Вызывать один раз при старте приложения.

    DSN должен содержать sslmode=require (строка из Supabase → Connect → Session pooler).
    """
    global _pool
    if _pool is not None:
        return
    dsn = settings.supabase_db_dsn
    if not dsn:
        raise RuntimeError("SUPABASE_DB_DSN не задан в .env")
    # Lock + повторная проверка: два конкурентных вызова не создадут два пула.
    async with _pool_lock:
        if _pool is not None:
            return
        _pool = await asyncpg.create_pool(
            dsn=dsn,
            min_size=1,
            max_size=10,
            command_timeout=30,
            init=_init_connection,
        )
    logger.info("DB pool created (min=1, max=10)")


async def close_pool() -> None:
    """Закрыть пул при остановке приложения. Безопасно вызывать если пула нет."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
        logger.info("DB pool closed")


def _get_pool() -> asyncpg.Pool:
    """Вернуть активный пул или упасть с понятной ошибкой."""
    if _pool is None:
        raise RuntimeError("DB pool не инициализирован — вызови init_pool()")
    return _pool


def is_ready() -> bool:
    """Готова ли БД (пул создан). Позволяет обработчику не падать без БД."""
    return _pool is not None


def _validate_columns(fields: dict) -> None:
    """Проверить, что все имена колонок из whitelist (защита от инъекции в имя)."""
    unknown = set(fields) - LEAD_COLUMNS
    if unknown:
        raise ValueError(f"Недопустимые колонки leads: {sorted(unknown)}")


# Сравнение whitelist ↔ лид по канону номера: импорт HubSpot лежит как 'wa_52…',
# Wazzup шлёт 'wa_521…' — это один номер (см. phones.py). Точное '=' их не матчит.
_WL_JOIN = f"{sql_canonical('w.phone')} = {sql_canonical('l.phone')}"

# ===== Запросы =====

async def get_lead_by_phone(phone: str) -> dict | None:
    """Вернуть лида по телефону (бизнес-ключ) или None.

    Ищем по всем формам номера (wa_521…/wa_52… — один мексиканский номер);
    точное совпадение приоритетнее."""
    variants = phone_variants(phone) or [phone]
    try:
        row = await _get_pool().fetchrow(
            "SELECT * FROM leads WHERE phone = ANY($1::text[]) "
            "ORDER BY (phone = $2) DESC LIMIT 1", variants, phone)
    except Exception:
        logger.exception("get_lead_by_phone failed: phone=%s", phone)
        raise
    return dict(row) if row else None


async def resolve_lead_phone(phone: str) -> str:
    """Под каким ключом лид УЖЕ хранится (другая форма того же номера) — иначе phone как есть.

    Нужен, чтобы входящее в другом формате (wa_52… vs wa_521…) не создало дубль лида.
    Хранимый формат не меняем. Сбой БД → phone как есть (поведение как раньше)."""
    variants = phone_variants(phone) or [phone]
    try:
        found = None
        if len(variants) >= 2:
            found = await _get_pool().fetchval(
                "SELECT phone FROM leads WHERE phone = ANY($1::text[]) "
                "ORDER BY (phone = $2) DESC LIMIT 1", variants, phone)
        if not found and not await _get_pool().fetchval("SELECT 1 FROM leads WHERE phone = $1", phone):
            # карточку объединили с другой (дубли, 2026-11-28): старый ключ ведет в основную
            found = await _get_pool().fetchval(
                "SELECT phone FROM leads WHERE extra_data->'merged_aliases' ?| $1::text[] LIMIT 1", list(variants))
    except Exception:
        logger.exception("resolve_lead_phone failed: phone=%s", phone)
        return phone
    return found or phone


async def upsert_lead(phone: str, **fields) -> dict:
    """INSERT нового лида или UPDATE существующего по phone.

    ON CONFLICT (phone) — работает благодаря UNIQUE-констрейнту leads_phone_key.
    При конфликте обновляются только переданные поля (+ updated_at). Возвращает строку.
    """
    _validate_columns(fields)
    cols = list(fields.keys())
    insert_cols = ["phone"] + cols
    placeholders = [f"${i}" for i in range(1, len(insert_cols) + 1)]
    values = [phone] + [fields[c] for c in cols]

    if cols:
        # EXCLUDED.<col> — значение, которое пытались вставить (не дублируем параметры).
        update_set = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols) + ", updated_at = now()"
    else:
        update_set = "updated_at = now()"

    sql = (
        f"INSERT INTO leads ({', '.join(insert_cols)}) "
        f"VALUES ({', '.join(placeholders)}) "
        f"ON CONFLICT (phone) DO UPDATE SET {update_set} "
        f"RETURNING *"
    )
    try:
        row = await _get_pool().fetchrow(sql, *values)
    except Exception:
        logger.exception("upsert_lead failed: phone=%s fields=%s", phone, list(fields))
        raise
    return dict(row)


async def insert_message(
    lead_phone: str,
    direction: str,
    sender: str,
    text: str,
    *,
    external_message_id: str | None = None,
    message_uid: str | None = None,
    meta: dict | None = None,
    processed: bool = False,
) -> bool:
    """Вставить сообщение идемпотентно. Вернуть True если вставлено, False если дубль.

    Идемпотентность:
      - external_message_id задан → ON CONFLICT (lead_phone, external_message_id) DO NOTHING
        (составной UNIQUE messages_external_uid; lead_phone у нас всегда есть)
      - иначе message_uid задан    → ON CONFLICT (message_uid) DO NOTHING (idx_messages_uid_unique)
      - иначе                      → обычный INSERT
    Дубль определяется по отсутствию RETURNING-строки (DO NOTHING не вернёт id).
    """
    cols = ["lead_phone", "direction", "sender", "text", "processed"]
    values: list = [lead_phone, direction, sender, text, processed]

    if external_message_id is not None:
        cols.append("external_message_id")
        values.append(external_message_id)
    if message_uid is not None:
        cols.append("message_uid")
        values.append(message_uid)
    if meta is not None:
        cols.append("meta")
        values.append(meta)  # dict → jsonb (кодек в _init_connection)

    placeholders = [f"${i}" for i in range(1, len(values) + 1)]

    if external_message_id is not None:
        conflict = "ON CONFLICT (lead_phone, external_message_id) DO NOTHING"
    elif message_uid is not None:
        conflict = "ON CONFLICT (message_uid) DO NOTHING"
    else:
        conflict = ""

    sql = (
        f"INSERT INTO messages ({', '.join(cols)}) "
        f"VALUES ({', '.join(placeholders)}) "
        f"{conflict} "
        f"RETURNING id"
    )
    try:
        row = await _get_pool().fetchrow(sql, *values)
    except UniqueViolationError:
        # Страховка: конфликт по ДРУГОМУ UNIQUE, чем нацелен ON CONFLICT.
        # Например заданы оба ID: таргет — (lead_phone, external_message_id),
        # а дублируется message_uid по отдельному индексу. Это тоже дубль → False.
        logger.info(
            "insert_message: дубль по другому UNIQUE (lead_phone=%s ext_id=%s uid=%s)",
            lead_phone, external_message_id, message_uid,
        )
        return False
    except Exception:
        logger.exception(
            "insert_message failed: lead_phone=%s ext_id=%s uid=%s",
            lead_phone, external_message_id, message_uid,
        )
        raise
    return row is not None


async def get_conversation_history(phone: str, limit: int = 30) -> list[dict]:
    """Вернуть ПОСЛЕДНИЕ limit сообщений лида в хронологическом порядке (старые → новые).

    Баг (нашли 2026-08-01): раньше был плоский `ORDER BY created_at ASC LIMIT $2` —
    это отдавало САМЫЕ СТАРЫЕ limit сообщений с начала переписки, а не последние.
    У любого лида с историей длиннее limit (main.py зовёт с 15) AI годами видел только
    начало диалога и не видел ничего свежего — переспрашивал уже отвеченное, путал
    контекст. Фикс: берём последние limit по DESC во вложенном запросе, потом
    пересортировываем ASC для отдачи — контракт функции (хронологический порядок)
    не меняется, меняется только ВЫБОРКА (последние, не первые)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT * FROM ("
            "  SELECT * FROM messages WHERE lead_phone = $1"
            "  ORDER BY created_at DESC LIMIT $2"
            ") AS recent ORDER BY created_at ASC",
            phone,
            limit,
        )
    except Exception:
        logger.exception("get_conversation_history failed: phone=%s limit=%s", phone, limit)
        raise
    return [dict(r) for r in rows]


async def update_lead_fields(phone: str, **fields) -> dict | None:
    """Обновить только переданные поля лида (+ updated_at). Вернуть строку или None.

    Имена колонок — только из whitelist. Пустой fields → просто вернуть текущего
    лида (без пустого SET). None если лида нет.
    """
    if not fields:
        return await get_lead_by_phone(phone)

    _validate_columns(fields)
    cols = list(fields.keys())
    set_parts = [f"{c} = ${i}" for i, c in enumerate(cols, start=1)]
    set_clause = ", ".join(set_parts) + ", updated_at = now()"
    phone_param = f"${len(cols) + 1}"
    values = [fields[c] for c in cols] + [phone]

    sql = f"UPDATE leads SET {set_clause} WHERE phone = {phone_param} RETURNING *"
    try:
        row = await _get_pool().fetchrow(sql, *values)
    except Exception:
        logger.exception("update_lead_fields failed: phone=%s fields=%s", phone, list(fields))
        raise
    return dict(row) if row else None


async def reopen_inbound(phone: str, ids: list) -> int:
    """Чат вернули боту, а лид ждет ответа: его последние входящие снова «не обработаны», и их разберет обычный путь
    (main._process_burst: пауза, фильтры, фото, оплата…), как будто они только пришли (2026-12-07)."""
    if not ids:
        return 0
    try:
        r = await _get_pool().execute(
            "UPDATE messages SET processed = false WHERE lead_phone = $1 AND direction = 'inbound' AND id = ANY($2)",
            phone, list(ids))
        return int(r.split()[-1]) if r else 0
    except Exception:
        logger.exception("reopen_inbound failed: phone=%s", phone)
        raise


async def get_unprocessed_inbound(phone: str) -> list[dict]:
    """Непроцессенные входящие сообщения лида (для склейки залпа на флаше debounce)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT * FROM messages "
            "WHERE lead_phone = $1 AND direction = 'inbound' AND processed = false "
            "ORDER BY created_at ASC",
            phone,
        )
    except Exception:
        logger.exception("get_unprocessed_inbound failed: phone=%s", phone)
        raise
    return [dict(r) for r in rows]


async def update_message_text(message_id, text: str) -> None:
    """Обновить текст сообщения по id (для транскрипта голосового вместо плейсхолдера).

    Не критично для ответа текущего залпа (combined уже несёт транскрипт), но чинит
    историю: следующий вызов увидит реальный текст, а не '[voice message]'.
    """
    try:
        await _get_pool().execute(
            "UPDATE messages SET text = $1 WHERE id = $2", text, message_id,
        )
    except Exception:
        # Не роняем обработку залпа из-за косметики истории — только лог.
        logger.exception("update_message_text failed: id=%s", message_id)


async def phones_with_unprocessed_inbound() -> list[str]:
    """Уникальные номера с непроцессенными входящими (для startup-sweep после рестарта).

    debounce-таймеры живут в памяти и теряются при рестарте — эти лиды иначе зависнут
    с processed=false навсегда. На старте прогоняем их через debounce заново.
    """
    try:
        rows = await _get_pool().fetch(
            "SELECT DISTINCT lead_phone FROM messages "
            "WHERE direction = 'inbound' AND processed = false"
        )
    except Exception:
        logger.exception("phones_with_unprocessed_inbound failed")
        raise
    return [r["lead_phone"] for r in rows]


# ===== Планировщик и настройки ивента (блок 13) =====

async def get_setting(key: str) -> str | None:
    """Значение из app_settings по ключу (или None)."""
    try:
        return await _get_pool().fetchval("SELECT value FROM app_settings WHERE key = $1", key)
    except Exception:
        logger.exception("get_setting failed: key=%s", key)
        raise


async def get_settings(keys: list[str]) -> dict:
    """Bulk: {key: value} для набора ключей (отсутствующие — не в словаре)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT key, value FROM app_settings WHERE key = ANY($1::text[])", keys)
    except Exception:
        logger.exception("get_settings failed: keys=%s", keys)
        raise
    return {r["key"]: r["value"] for r in rows}


async def set_setting(key: str, value: str) -> None:
    """Записать app_settings (upsert)."""
    try:
        await _get_pool().execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES ($1, $2, now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            key, value,
        )
    except Exception:
        logger.exception("set_setting failed: key=%s", key)
        raise
    logger.info("app_settings: %s = %r", key, value)


async def due_followups(no_followup_stages: list[str], max_followups: int,
                        quiet_hours: int, limit: int = 50,
                        max_silence_days: int = 21, sin_audiencia_evento: bool = False) -> list[dict]:
    """Лиды, которым пора фоллоу-ап: next_followup_at<=now, auto, не do_not_contact,
    стадия не в no_followup_stages, попыток < max, НЕ в whitelist. Свежие сверху по сроку.

    Страховка от нуджа активного лида: НЕ шлём, если last_inbound_at свежее «тихого окна»
    (лид писал за последние quiet_hours часов — значит не молчун). Двойная защита к сбросу
    таймера на входящем (main.reset_followup_timer).

    Защита от залпа: только лиды, писавшие за последние max_silence_days дней (молчун
    дольше / ни разу не писавший — не догоняем вообще).

    Один проактивный текст за раз (аудит 2026-12-11: в тик 10:05 за день до ивента лиду ушли догон, «после звонка»
    и напоминание T-1 с фото): не догоняем, если за 20 часов лиду уже что-то уходило (sql_sin_salientes_20h), и —
    sin_audiencia_evento=True (сегодня T-1 или день ивента) — аудиторию ивента (selected_service='event', ей сегодня
    уходит напоминание). Это фильтр в SQL, а не пропуск в цикле: таймер не трогаем, догон уйдет в следующий тик
    после, и пропущенные не забивают LIMIT. en_espera — лист ожидания следующего ивента (funnel.en_lista_espera)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT l.phone, l.funnel_stage, COALESCE(l.followup_sent_count, 0) AS followup_sent_count, "
            "       l.whatsapp_name, l.name, "
            # анкета-сигналы + звонок + теги → для стадийного выбора догона (funnel.followup_scenario_for)
            "       l.email, l.date_of_birth, l.country, l.desired_partner_age, l.videocall_at, l.tags, "
            "       l.interest, l.is_single, l.age, l.profession, l.photo_received, l.videocall_event_id, "
            # лист ожидания — любой, без даты объявления ивента: «te aviso» = догонами его не гоним (literal NULL)
            f"       l.selected_service, {sql_en_espera('l', 'NULL')} AS en_espera "
            f"FROM leads l LEFT JOIN bot_whitelist w ON {_WL_JOIN} "
            "WHERE l.next_followup_at IS NOT NULL AND l.next_followup_at <= now() "
            "  AND l.mode = 'auto' AND COALESCE(l.do_not_contact, false) = false "
            # ждёт одобрения своей соцсети вместо фото — бот молчит и не догоняет (2026-11-27)
            "  AND (l.extra_data->'red_pendiente' IS NULL OR l.photo_received IS TRUE) "
            # фото ждет решения человека — тоже не догоняем (2026-12-07)
            "  AND (l.extra_data->'foto_pendiente' IS NULL OR l.photo_received IS TRUE) "
            "  AND l.funnel_stage <> ALL($1::text[]) "
            "  AND COALESCE(l.followup_sent_count, 0) < $2 "
            "  AND (l.last_inbound_at IS NULL OR l.last_inbound_at <= now() - make_interval(hours => $3)) "
            "  AND l.last_inbound_at >= now() - make_interval(days => $5) "
            "  AND w.phone IS NULL "
            f"  AND {sql_sin_salientes_20h('l')} "
            "  AND NOT ($6::boolean AND COALESCE(l.selected_service, '') = 'event') "
            "ORDER BY l.next_followup_at ASC LIMIT $4",
            no_followup_stages, max_followups, quiet_hours, limit, max_silence_days, bool(sin_audiencia_evento),
        )
    except Exception:
        logger.exception("due_followups failed")
        raise
    return [dict(r) for r in rows]


async def anketa_saved(phone: str) -> bool:
    """Записана ли уже анкета лида в Google Sheet (дедуп: extra_data.anketa_saved).

    Сбой → False (лучше записать повторно, чем потерять; но обычно дедуп сработает)."""
    try:
        v = await _get_pool().fetchval(
            "SELECT COALESCE((extra_data->>'anketa_saved')::boolean, false) "
            "FROM leads WHERE phone = $1", phone)
        return bool(v)
    except Exception:
        logger.exception("anketa_saved failed: phone=%s", phone)
        return False


async def set_contact_phone(phone: str, number: str, overwrite: bool) -> None:
    """Номер лида из Telegram → extra_data.contact_phone (без новой колонки, 2026-11-26).
    overwrite=False — только если номера ещё нет (написал цифрами); True — кнопка «поделиться»."""
    cond = "" if overwrite else " AND NOT (COALESCE(extra_data, '{}'::jsonb) ? 'contact_phone')"
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
            "|| jsonb_build_object('contact_phone', $2::text), updated_at = now() "
            f"WHERE phone = $1{cond}", phone, number)
    except Exception:
        logger.exception("set_contact_phone failed: phone=%s", phone)
        raise


async def set_tg_username(phone: str, username: str) -> None:
    """@username лида из Telegram → extra_data.tg_username (написать ему лично, если номера нет;
    2026-11-26). Пишем только при изменении — не трогаем updated_at на каждом сообщении."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
            "|| jsonb_build_object('tg_username', $2::text), updated_at = now() "
            "WHERE phone = $1 AND COALESCE(extra_data->>'tg_username', '') <> $2", phone, username)
    except Exception:
        logger.exception("set_tg_username failed: phone=%s", phone)
        raise


async def mark_anketa_saved(phone: str) -> None:
    """Пометить, что анкета лида записана в Sheet (extra_data.anketa_saved=true)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
            "|| '{\"anketa_saved\": true}'::jsonb, updated_at = now() WHERE phone = $1",
            phone)
    except Exception:
        logger.exception("mark_anketa_saved failed: phone=%s", phone)
        raise


async def arm_followup_if_missing(phone: str, hours: int) -> None:
    """Взвести первый таймер догона, ЕСЛИ он ещё не стоит (next_followup_at IS NULL).

    Нужно для лидов, застрявших на 'new' (стадия проставляется дефолтом при INSERT, не через
    set_funnel_stage, поэтому таймер не ставится). Зовём после ответа бота. Существующий
    таймер (например от смены стадии) НЕ трогаем — не сбиваем расписание догонов."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET next_followup_at = now() + make_interval(hours => $2), "
            "followup_sent_count = 0, updated_at = now() "
            "WHERE phone = $1 AND next_followup_at IS NULL",
            phone, hours,
        )
    except Exception:
        logger.exception("arm_followup_if_missing failed: phone=%s", phone)
        raise


async def reset_followup_timer(phone: str, hours: int) -> None:
    """Сброс таймера тишины на ЛЮБОМ входящем от лида (он активен → не нудим).

    В отличие от arm_followup_if_missing (ставит только если NULL) — ставит ВСЕГДА:
    next_followup_at = now()+hours, followup_sent_count=0 (свежий отсчёт молчания).
    Так догон = «N дней РЕАЛЬНОГО молчания», а не «N дней с одной установки»."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET next_followup_at = now() + make_interval(hours => $2), "
            "followup_sent_count = 0, updated_at = now() WHERE phone = $1",
            phone, hours,
        )
    except Exception:
        logger.exception("reset_followup_timer failed: phone=%s", phone)
        raise


# ===== Суточные счётчики (антибан-лимит рассылки) — в app_settings, ключ по дате Мехико =====
# Сутки по Мехико, не по UTC: иначе лимит обнулялся в 18:00 по Мехико (решение 2026-10-21).
_COUNTER_TZ = ZoneInfo("America/Mexico_City")


def _daily_counter_key(name: str, now: datetime | None = None) -> str:
    day = (now or datetime.now(timezone.utc)).astimezone(_COUNTER_TZ).date()
    return f"counter:{name}:{day.isoformat()}"


async def get_daily_counter(name: str) -> int:
    """Сколько отправлено сегодня (по Мехико) по счётчику name. Нет ключа → 0."""
    v = await get_setting(_daily_counter_key(name))
    return int(v) if v and v.strip().isdigit() else 0


async def incr_daily_counter(name: str) -> int:
    """Инкремент сегодняшнего счётчика name (+1). Вернуть новое значение. Персистентно
    в app_settings (переживает рестарт), ключ по дате → авто-сброс на новые сутки."""
    new = await get_daily_counter(name) + 1
    await set_setting(_daily_counter_key(name), str(new))
    return new


async def get_daily_amount(name: str) -> float:
    """Сумма за сегодня (по Мехико) по счётчику name (например, расход OpenAI в $)."""
    v = await get_setting(_daily_counter_key(name))
    try:
        return float(v) if v else 0.0
    except ValueError:
        return 0.0


async def get_daily_amount(name: str) -> float:
    """Сегодняшняя сумма name (по Мехико), например расход OpenAI режима rag. Нет ключа → 0."""
    v = await get_setting(_daily_counter_key(name))
    try:
        return float(v) if v and v.strip() else 0.0
    except ValueError:
        return 0.0


async def add_daily_amount(name: str, amount: float) -> float:
    """Прибавить amount к сегодняшней сумме name одним запросом (атомарно: параллельные
    ответы разных лидов не теряют приращения, code-review 2026-10-22). Вернуть новое значение."""
    row = await _get_pool().fetchrow(
        "INSERT INTO app_settings (key, value, updated_at) VALUES ($1, $2, now()) "
        "ON CONFLICT (key) DO UPDATE SET value = to_char("
        "COALESCE(NULLIF(app_settings.value, '')::numeric, 0) + EXCLUDED.value::numeric, "
        "'FM999999990.000000'), updated_at = now() RETURNING value",
        _daily_counter_key(name), f"{float(amount):.6f}")
    return float(row["value"])


async def update_memory_summary(phone: str, resumen: str, last_message_id, count: int) -> None:
    """Сводка памяти лида (режим rag, миграция 008)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET memoria_resumen = $2, memoria_hasta_message_id = $3, "
            "memoria_mensajes = $4, memoria_updated_at = now() WHERE phone = $1",
            phone, resumen, last_message_id, count)
    except Exception:
        logger.exception("update_memory_summary failed: phone=%s", phone)
        raise


async def update_rag_state(phone: str, estado: dict) -> None:
    """Состояние режима rag (уход от темы подряд, возвраты), миграция 008."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET rag_estado = $2 WHERE phone = $1", phone, estado)
    except Exception:
        logger.exception("update_rag_state failed: phone=%s", phone)
        raise


async def leads_needing_summary(min_messages: int, quiet_hours: int, limit: int) -> list[str]:
    """Лиды, которые молчат > quiet_hours, с перепиской > min_messages и отставшей сводкой
    (покрыто меньше, чем всего сообщений минус 40 минус 20). Миграция 008."""
    try:
        rows = await _get_pool().fetch(
            "SELECT m.lead_phone FROM messages m JOIN leads l ON l.phone = m.lead_phone "
            "WHERE NOT COALESCE(l.do_not_contact, false) "
            "GROUP BY m.lead_phone, l.memoria_mensajes "
            "HAVING count(*) > $1 AND max(m.created_at) < now() - make_interval(hours => $2) "
            "AND count(*) - 40 - COALESCE(l.memoria_mensajes, 0) >= 20 "
            "ORDER BY max(m.created_at) DESC LIMIT $3",
            min_messages, quiet_hours, limit)
    except Exception:
        logger.exception("leads_needing_summary failed")
        raise
    return [r["lead_phone"] for r in rows]


async def clear_followup(phone: str) -> None:
    """Снять таймер догона без отметки «отправлено» (догонять не нужно: звонок назначен, не холост и т.п.)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET next_followup_at = NULL, updated_at = now() WHERE phone = $1", phone)
    except Exception:
        logger.exception("clear_followup failed: phone=%s", phone)
        raise


async def mark_followup_sent(phone: str, next_followup_at) -> None:
    """Инкремент followup_sent_count + новый next_followup_at (или None → NULL, финиш)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET followup_sent_count = COALESCE(followup_sent_count, 0) + 1, "
            "next_followup_at = $2, updated_at = now() WHERE phone = $1",
            phone, next_followup_at,
        )
    except Exception:
        logger.exception("mark_followup_sent failed: phone=%s", phone)
        raise


# ── Билет на ЭТОТ ивент, лист ожидания, «писали за 20 часов» (аудит рассылок 2026-12-11) ──
# Фрагменты SQL для рассылок планировщика. a — алиас leads; fecha/desde — ИМЕНА параметров ('$3'), не значения.
# fecha — дата текущего ивента 'ГГГГ-ММ-ДД' (везде как $N::text, в дату — уже в SQL; пусто/мусор не передавать —
# только валидная дата или None), desde — timestamptz «когда объявлен ивент» (memory.evento_desde, может быть NULL).

def _fecha_iso(v) -> str | None:
    """Дата ивента для SQL-параметра: только 'ГГГГ-ММ-ДД', иначе None ('' в ::date уронил бы весь запрос)."""
    try:
        return datetime.strptime((v or "").strip(), "%Y-%m-%d").date().isoformat()
    except (ValueError, TypeError, AttributeError):
        return None


def sql_boleto_evento(a: str, fecha: str, desde: str) -> str:
    """Условие «у лида билет именно на текущий ивент» (никогда не NULL — годится под NOT).

    Стадия «Купил билет» сама по себе — нет: ее никто не сбрасывает, и покупатель ноябрьского ивента в декабре
    получал тексты оплатившего («cómo te fue ayer?» про ивент, на который не покупал) и выпадал из «после звонка».
    Билет на этот ивент — любое из (как memory.boleto_del_evento_actual у ответов бота, плюс сделки и гости):
      - сделка «Ивент» «купил» с датой этого ивента (подтверждение оплаты пишет дату — actions._deal_paid);
      - сделка «Ивент» «купил» без даты (итог звонка, перенос в CRM), закрытая после объявления ивента;
      - в списке гостей этого ивента «оплатил» / «пришел» (extra_data.event_guests[дата]);
      - стадия «Купил билет» поставлена после объявления ивента или с датой этого ивента в meta."""
    return (
        f"(EXISTS (SELECT 1 FROM deals bd WHERE bd.lead_phone = {a}.phone AND bd.product = 'event' "
        f"AND bd.status = 'won' AND (bd.event_date = ({fecha}::text)::date "
        f"OR (bd.event_date IS NULL AND bd.closed_at >= {desde}::timestamptz))) "
        f"OR COALESCE({a}.extra_data->'event_guests'->({fecha}::text)->>'status' IN ('paid', 'attended'), false) "
        f"OR (COALESCE({a}.funnel_stage, '') = 'event_attended' AND EXISTS (SELECT 1 FROM funnel_events bf "
        f"WHERE bf.lead_phone = {a}.phone AND bf.to_stage = 'event_attended' "
        f"AND (bf.meta->>'event_date' = {fecha}::text OR bf.changed_at >= {desde}::timestamptz))))"
    )


def sql_en_espera(a: str, desde: str) -> str:
    """Условие «лид в листе ожидания следующего ивента» (никогда не NULL). После «no puedo» бот обещает «te apunto
    para el siguiente evento y te aviso con tiempo» — продавать ему текущий ивент нельзя.
      - сделка «Ивент» в «Следующий ивент» (deferred), поставленная после объявления текущего ивента (desde). Раньше —
        ждал как раз этого ивента («te aviso en cuanto tengamos la próxima fecha»): рассылка этого ивента и есть
        обещанное «aviso». desde = NULL (неизвестно или передан литерал NULL) — любая deferred-сделка;
      - флаг rag_estado.espera_siguiente_evento (режим agente) с датой espera_desde после объявления текущего ивента.
        Без даты (старые записи) — не исключаем: иначе он не узнал бы и о следующем ивенте, которого ждет."""
    return (
        f"(EXISTS (SELECT 1 FROM deals ed WHERE ed.lead_phone = {a}.phone AND ed.product = 'event' "
        f"AND ed.status = 'deferred' AND ({desde}::timestamptz IS NULL OR ed.stage_changed_at IS NULL "
        f"OR ed.stage_changed_at >= {desde}::timestamptz)) "
        f"OR (COALESCE({a}.rag_estado->>'espera_siguiente_evento', '') = 'true' "
        f"AND ({desde}::timestamptz IS NULL "
        f"OR COALESCE(({a}.rag_estado->>'espera_desde')::timestamptz >= {desde}::timestamptz, false))))"
    )


def sql_pago_avisado(a: str, fecha: str) -> str:
    """«ya pagué» по этому ивенту за последние 48 часов (main._payment_reply). Не подтвердили за 48 часов — отметка не
    действует, ему снова продаем билет: ложное «ya pagué» не должно выкинуть его из продажи навсегда (ревью
    2026-12-11). Подтвердили — он и так «оплатил» (sql_boleto_evento)."""
    return (f"COALESCE({a}.extra_data->'pago_avisado'->>'event_date' = {fecha}::text "
            f"AND ({a}.extra_data->'pago_avisado'->>'at')::timestamptz > now() - interval '48 hours', false)")


def sql_sin_salientes_20h(a: str = "l") -> str:
    """Условие «за 20 часов лиду ничего не уходило» (бот или человек) — как у своих фоллоу апов (cfu_candidates).
    Догоны и «после звонка» не шлем вдогонку другой рассылке/разговору; таймер не сбрасываем — уйдет позже."""
    return (f"NOT EXISTS (SELECT 1 FROM messages s20 WHERE s20.lead_phone = {a}.phone "
            "AND s20.direction = 'outbound' AND s20.created_at > now() - interval '20 hours')")


async def event_recipients(exclude_stages: list[str], kind: str, event_date: str,
                           limit: int = 30,
                           exclude_phones: frozenset[str] = frozenset(),
                           only_paid: bool = False,
                           desde: datetime | None = None) -> list[dict]:
    """Кому слать напоминания об ивенте: selected_service='event', mode='auto',
    не do_not_contact, стадия не в exclude_stages, НЕ в whitelist (клиенты агентства
    исключаются полностью — их ведёт Аня напрямую), и это напоминание (kind+event_date)
    ЕЩЁ НЕ отправлено (см. events/event_reminder_sent). LIMIT — антибан-порция (остаток
    догонит след. тик).

    exclude_phones — тестовые/bypass-номера (SILENT_BYPASS_PHONES): их тестовые диалоги
    могут выставить selected_service='event' точно так же, как у реального лида — но
    в РЕАЛЬНУЮ рассылку они попадать не должны (2026-08-06, явное требование владельца).

    ИСПРАВЛЕНО (2026-08-06): раньше LIMIT был БЕЗ ORDER BY и без исключения уже
    отправленных — дедуп по идемпотентности шёл ПОСЛЕ выборки, в Python-цикле
    вызывающего кода. На каждом следующем тике SQL без ORDER BY возвращал ТЕ ЖЕ
    ≤30 строк (данные не менялись), все они уже были отправлены → цикл их пропускал,
    sent=0, а лиды после 30-го никогда не попадали в выборку вообще. Теперь дедуп —
    в SQL (NOT EXISTS), LIMIT реально означает «следующие N ещё не отправленных»;
    ORDER BY для детерминированности порядка между тиками.
    mode='auto' — не пишем тем, кого Аня ведёт вручную (/takeover).
    Выбор шаблона (2026-12-11, раньше — по одной стадии, а ее никто не сбрасывает после ивента):
    pagado — клиент агентства или билет именно на этот ивент (sql_boleto_evento) → без ссылки;
    pago_avisado — написал «ya pagué» по этому ивенту и ждет подтверждения (main._payment_reply) → билет ему
    тоже не продаем. Лист ожидания следующего ивента (sql_en_espera) не получает ничего.
    Ждущих проверки фото/Instagram НЕ исключаем: владелица 2026-11-27 — «ссылка пусть отправляется, пусть
    покупают» (tests/test_red_social_revision_2026_11_27.py).
    only_paid — только pagado (check-in после ивента). desde — когда объявлен ивент (memory.evento_desde)."""
    pagado = f"(COALESCE(l.funnel_stage, '') = 'client_agency' OR {sql_boleto_evento('l', '$3', '$7')})"
    try:
        rows = await _get_pool().fetch(
            f"SELECT l.phone, l.whatsapp_name, l.name, l.funnel_stage, {pagado} AS pagado, "
            f"{sql_pago_avisado('l', '$3')} AS pago_avisado "
            f"FROM leads l LEFT JOIN bot_whitelist w ON {_WL_JOIN} "
            "WHERE l.selected_service = 'event' "
            "  AND l.mode = 'auto' "
            "  AND COALESCE(l.do_not_contact, false) = false "
            "  AND l.funnel_stage <> ALL($1::text[]) "
            "  AND w.phone IS NULL "
            "  AND NOT EXISTS (SELECT 1 FROM events e WHERE e.lead_phone = l.phone "
            "                  AND e.event_type = $2 AND e.meta->>'event_date' = $3::text) "
            f"  AND {sql_canonical('l.phone')} <> ALL($5::text[]) "
            f"  AND NOT {sql_en_espera('l', '$7')} "
            f"  AND (NOT $6::boolean OR {pagado}) "
            "ORDER BY l.created_at "
            "LIMIT $4",
            exclude_stages, kind, event_date, limit,
            [c for c in (canonical_phone(p) for p in exclude_phones) if c],
            bool(only_paid), desde,
        )
    except Exception:
        logger.exception("event_recipients failed: kind=%s event_date=%s", kind, event_date)
        raise
    return [dict(r) for r in rows]


async def event_reminder_sent(phone: str, kind: str, event_date: str) -> bool:
    """Уже слали это напоминание (kind) на эту дату ивента? Идемпотентность через events."""
    try:
        row = await _get_pool().fetchrow(
            "SELECT 1 FROM events WHERE lead_phone = $1 AND event_type = $2 "
            "AND meta->>'event_date' = $3",
            phone, kind, event_date,
        )
    except Exception:
        logger.exception("event_reminder_sent failed: phone=%s kind=%s", phone, kind)
        raise
    return row is not None


async def log_event_reminder(phone: str, kind: str, event_date: str) -> None:
    """Отметить отправку напоминания (kind) на дату ивента — маркер идемпотентности."""
    try:
        await _get_pool().execute(
            "INSERT INTO events (lead_phone, event_type, meta) "
            "VALUES ($1, $2, jsonb_build_object('event_date', $3::text))",
            phone, kind, event_date,
        )
    except Exception:
        logger.exception("log_event_reminder failed: phone=%s kind=%s", phone, kind)
        raise


async def log_event_meta(phone: str, kind: str, meta: dict) -> None:
    """Маркер в events с произвольной meta (опрос после ивента, отзывы — 2026-11-03)."""
    try:
        await _get_pool().execute(
            "INSERT INTO events (lead_phone, event_type, meta) VALUES ($1, $2, $3::jsonb)",
            phone, kind, meta)                        # dict: jsonb кодирует кодек пула (_init_connection)
    except Exception:
        logger.exception("log_event_meta failed: phone=%s kind=%s", phone, kind)
        raise


async def phones_with_event(kind: str, event_date: str) -> set[str]:
    """Номера с маркером kind на эту дату ивента."""
    try:
        rows = await _get_pool().fetch(
            "SELECT DISTINCT lead_phone FROM events WHERE event_type = $1 AND meta->>'event_date' = $2",
            kind, event_date)
    except Exception:
        logger.exception("phones_with_event failed: kind=%s", kind)
        raise
    return {r["lead_phone"] for r in rows}


async def manager_wrote_since(phone: str, since) -> bool:
    """Человек (Аня/команда) писал лиду после since — бот в такой разговор не встревает."""
    try:
        return bool(await _get_pool().fetchval(
            # ручное из CRM хранится как sender='anna' + meta.manual=true (save_manual_message)
            "SELECT 1 FROM messages WHERE lead_phone = $1 AND direction = 'outbound' "
            "AND (sender = 'manager' OR meta->>'manual' = 'true') AND created_at > $2 LIMIT 1", phone, since))
    except Exception:
        logger.exception("manager_wrote_since failed: phone=%s", phone)
        raise


async def last_event_at(phone: str, kind: str):
    """Когда последний раз был маркер kind у лида (или None)."""
    try:
        return await _get_pool().fetchval(
            "SELECT max(created_at) FROM events WHERE lead_phone = $1 AND event_type = $2", phone, kind)
    except Exception:
        logger.exception("last_event_at failed: phone=%s kind=%s", phone, kind)
        raise


async def events_since(kind: str, since) -> list[dict]:
    """Маркеры kind после since (сводка отзывов) — с именем лида."""
    try:
        rows = await _get_pool().fetch(
            "SELECT e.lead_phone AS phone, e.meta, e.created_at, l.name, l.whatsapp_name FROM events e "
            "LEFT JOIN leads l ON l.phone = e.lead_phone WHERE e.event_type = $1 AND e.created_at > $2 "
            "ORDER BY e.created_at", kind, since)
    except Exception:
        logger.exception("events_since failed: kind=%s", kind)
        raise
    out = []
    for r in rows:
        meta = r["meta"]
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                meta = {}
        out.append({**dict(r), "meta": meta or {}})
    return out


async def event_guests() -> list[dict]:
    """Гости ивента: стадия «Гость ивента» (оплату подтвердили кнопкой или в мини-CRM), бот им может писать."""
    try:
        rows = await _get_pool().fetch(
            "SELECT phone, name, whatsapp_name, funnel_stage, do_not_contact FROM leads "
            "WHERE funnel_stage = 'event_attended' AND COALESCE(do_not_contact, false) = false ORDER BY name")
    except Exception:
        logger.exception("event_guests failed")
        raise
    return [dict(r) for r in rows]


async def event_reminder_sent_at(phone: str, kind: str, event_date: str):
    """Когда слали это напоминание (kind) на эту дату — created_at маркера или None.

    Для предупреждения о дубле в CRM («уже отправлено такого-то числа»)."""
    try:
        row = await _get_pool().fetchrow(
            "SELECT created_at FROM events WHERE lead_phone = $1 AND event_type = $2 "
            "AND meta->>'event_date' = $3 ORDER BY created_at LIMIT 1",
            phone, kind, event_date,
        )
    except Exception:
        logger.exception("event_reminder_sent_at failed: phone=%s kind=%s", phone, kind)
        raise
    return row["created_at"] if row else None


async def event_lead_candidates(limit: int = 200) -> list[dict]:
    """Кандидаты для ручного напоминания дня ивента: selected_service='event' и бот
    им пишет (не do_not_contact). БЕЗ фильтров авто-рассылки (mode/стадия) — Аня
    выбирает сама. Whitelist (клиенты/личные контакты Ани) исключаем явно: у старых
    лидов, перенесённых в whitelist, selected_service='event' может остаться (2026-10-15).
    """
    try:
        rows = await _get_pool().fetch(
            "SELECT l.phone, l.whatsapp_name, l.name, l.funnel_stage FROM leads l "
            f"LEFT JOIN bot_whitelist w ON {_WL_JOIN} "
            "WHERE l.selected_service = 'event' AND COALESCE(l.do_not_contact, false) = false "
            "  AND w.phone IS NULL "
            "ORDER BY l.funnel_stage, l.name LIMIT $1",
            limit,
        )
    except Exception:
        logger.exception("event_lead_candidates failed")
        raise
    return [dict(r) for r in rows]


async def set_videocall_at(phone: str, when) -> None:
    """Назначить/перенести время видеозвонка лида (сценарий 49).

    Сбрасываем videocall_reminded_at → NULL, чтобы напоминание за 2ч ушло заново
    на новое время (при переносе). when=None снимает назначение.
    """
    try:
        await _get_pool().execute(
            "UPDATE leads SET videocall_at = $2, videocall_reminded_at = NULL, "
            "updated_at = now() WHERE phone = $1",
            phone, when,
        )
    except Exception:
        logger.exception("set_videocall_at failed: phone=%s", phone)
        raise


def sin_recordatorio_hoy(when, now: datetime | None = None) -> bool:
    """Звонок записан в тот же день по Мехико: утреннее напоминание с кнопками не нужно (тест Арины 2026-12-11:
    записалась в 9:07 на 12:00, и через минуту пришло «buenos dias! tenemos una llamada hoy a las 12pm»)."""
    try:
        if when is None:
            return False
        now = now or datetime.now(_COUNTER_TZ)
        return when.astimezone(_COUNTER_TZ).date() == now.astimezone(_COUNTER_TZ).date()
    except Exception:
        return False


async def set_videocall_booking(phone: str, when, event_id: str, link: str,
                                assignee: str | None = None, conn=None, meet: str | None = None,
                                calendar: str | None = None, tipo: str | None = None) -> None:
    """Сохранить автозабронированный звонок: время + id события Google + ссылка на событие.

    videocall_event_id нужен для переноса/отмены (patch/delete). calendar_link — ссылка
    на само событие в Google Calendar (для Ани; лиду Meet шлёт она вручную). assignee —
    кто из троих (Аня/Мила/Рита) ведёт звонок, для мини-CRM (extra_data.videocall_assignee,
    без миграции схемы — extra_data уже jsonb).
    videocall_reminded_at сбрасываем → напоминание уйдёт на новое время; запись в тот же день — сразу «напомнили»
    (sin_recordatorio_hoy). conn — опц.
    соединение (когда вызывается внутри транзакции с advisory-lock от гонки).
    """
    executor = conn or _get_pool()
    # записался в день звонка — утреннее «buenos dias! tenemos una llamada hoy…» не шлем: считаем, что уже напомнили
    args = [phone, when, event_id, link, assignee, sin_recordatorio_hoy(when)]
    # meet — ссылка Google Meet (extra_data.videocall_meet); при переносе без новой ссылки старая остаётся.
    # calendar — в каком календаре событие (extra_data.videocall_calendar, 2026-10-28: календарь сменили, старые
    # брони остались в прежнем — напоминание, перенос и отмена ищут событие там, где оно создано)
    meet_sql = ""
    # tipo — evento/agencia (extra_data.videocall_tipo, 2026-12-02): название события при приглашении лида берется
    # из брони, а не из интереса, который мог смениться позже
    for key, val in (("videocall_meet", meet), ("videocall_calendar", calendar), ("videocall_tipo", tipo)):
        if val:
            args.append(val)
            meet_sql += f"  || jsonb_build_object('{key}', ${len(args)}::text) "
    try:
        await executor.execute(
            "UPDATE leads SET videocall_at = $2, videocall_event_id = $3, "
            "calendar_link = $4, videocall_reminded_at = CASE WHEN $6::boolean THEN now() END, updated_at = now(), "
            "extra_data = COALESCE(extra_data, '{}'::jsonb) "
            "  || jsonb_build_object('videocall_assignee', $5::text) "
            + meet_sql +
            "WHERE phone = $1",
            *args,
        )
    except Exception:
        logger.exception("set_videocall_booking failed: phone=%s", phone)
        raise


async def due_videocall_reminders(window_start, window_end, limit: int = 30) -> list[dict]:
    """Лиды, которым пора напомнить о звонке: videocall_at в окне [start, end],
    ещё не напоминали, mode='auto', не do_not_contact, НЕ в whitelist.

    Окно задаёт планировщик (≈ [now+1.5ч, now+2.5ч]) — попадание в «за 2 часа»
    с допуском на дискретность тика. Идемпотентность — по videocall_reminded_at.
    """
    try:
        rows = await _get_pool().fetch(
            "SELECT l.phone, l.whatsapp_name, l.name, l.videocall_at "
            f"FROM leads l LEFT JOIN bot_whitelist w ON {_WL_JOIN} "
            "WHERE l.videocall_at IS NOT NULL AND l.videocall_reminded_at IS NULL "
            "  AND l.videocall_at >= $1 AND l.videocall_at <= $2 "
            "  AND l.mode = 'auto' AND COALESCE(l.do_not_contact, false) = false "
            "  AND w.phone IS NULL "
            # Telegram — только утреннее напоминание с кнопками (confirmacion.py): один флаг videocall_reminded_at,
            # напоминание за 2 ч его бы опередило и кнопок бы не было (ревью 2026-11-26)
            "  AND l.phone NOT LIKE 'tg\\_%' "
            "ORDER BY l.videocall_at ASC LIMIT $3",
            window_start, window_end, limit,
        )
    except Exception:
        logger.exception("due_videocall_reminders failed")
        raise
    return [dict(r) for r in rows]


async def due_call_reminders(window_start, window_end, limit: int = 30) -> list[dict]:
    """Записанные ботом звонки в окне [start, end] без напоминания в день звонка (решение владелицы 2026-10-27).
    Ручной режим не мешает (это её сообщение по назначенному звонку); do_not_contact и whitelist — нет.
    Идемпотентность — videocall_reminded_at (set_videocall_booking сбрасывает его при переносе)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT l.phone, l.whatsapp_name, l.name, l.videocall_at, l.videocall_event_id, "
            "       l.extra_data->>'videocall_calendar' AS videocall_calendar "
            f"FROM leads l LEFT JOIN bot_whitelist w ON {_WL_JOIN} "
            "WHERE l.videocall_at IS NOT NULL AND l.videocall_event_id IS NOT NULL "
            "  AND l.videocall_reminded_at IS NULL "
            "  AND l.videocall_at >= $1 AND l.videocall_at <= $2 "
            "  AND COALESCE(l.do_not_contact, false) = false AND w.phone IS NULL "
            "ORDER BY l.videocall_at ASC LIMIT $3",
            window_start, window_end, limit,
        )
    except Exception:
        logger.exception("due_call_reminders failed")
        raise
    return [dict(r) for r in rows]


async def set_call_confirm(phone: str, estado: dict) -> None:
    """Состояние подтверждения звонка → extra_data.call_confirm (confirmacion.py, без новой колонки, 2026-11-26)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
            "|| jsonb_build_object('call_confirm', $2::jsonb), updated_at = now() WHERE phone = $1",
            phone, estado)   # jsonb-кодек пула сам делает json.dumps
    except Exception:
        logger.exception("set_call_confirm failed: phone=%s", phone)
        raise


async def clear_videocall_booking(phone: str) -> None:
    """Лид отменил звонок (confirmacion.py): снять бронь — время, событие, ссылку, отметку напоминания.
    Кто вёл и календарь в extra_data остаются (история); ссылку Meet убираем — к новой брони она не относится."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET videocall_at = NULL, videocall_event_id = NULL, calendar_link = NULL, "
            "videocall_reminded_at = NULL, extra_data = COALESCE(extra_data, '{}'::jsonb) - 'videocall_meet', "
            "updated_at = now() WHERE phone = $1", phone)
    except Exception:
        logger.exception("clear_videocall_booking failed: phone=%s", phone)
        raise


async def upcoming_booked_calls(since) -> list[dict]:
    """Звонки с событием в календаре от since (calsync — сверка с Google Календарем)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT phone, COALESCE(name, whatsapp_name) AS name, videocall_at, videocall_event_id, funnel_stage, "
            "extra_data->>'videocall_calendar' AS videocall_calendar, extra_data->>'videocall_assignee' AS assignee "
            "FROM leads WHERE videocall_at >= $1 AND videocall_event_id IS NOT NULL ORDER BY videocall_at LIMIT 200",
            since)
    except Exception:
        logger.exception("upcoming_booked_calls failed")
        raise
    return [dict(r) for r in rows]


async def move_videocall(phone: str, start, event_id: str, old_at) -> bool:
    """Звонок передвинули в календаре: новое время; утреннее напоминание и подтверждение — заново.
    Перенос на сегодня (по Мехико) — как запись в тот же день (set_videocall_booking): считаем, что уже напомнили,
    иначе через пару минут после переноса уходило «buenos dias! tenemos una llamada hoy», а подтвердившему утром —
    второе такое же. На другой день — напоминание заново (NULL).
    Только если бронь та же, что видела сверка (бот мог ее только что поменять). True — обновили."""
    try:
        row = await _get_pool().fetchrow(
            "UPDATE leads SET videocall_at = $2, videocall_reminded_at = CASE WHEN $5::boolean THEN now() END, "
            "extra_data = COALESCE(extra_data, '{}'::jsonb) - 'call_confirm', updated_at = now() "
            "WHERE phone = $1 AND videocall_event_id = $3 AND videocall_at = $4 RETURNING phone",
            phone, start, event_id, old_at, sin_recordatorio_hoy(start))
    except Exception:
        logger.exception("move_videocall failed: phone=%s", phone)
        raise
    return row is not None


async def drop_videocall_if_same(phone: str, event_id: str, old_at) -> bool:
    """Событие пропало из календаря: снять бронь, только если она та же, что видела сверка. True — сняли."""
    try:
        row = await _get_pool().fetchrow(
            "UPDATE leads SET videocall_at = NULL, videocall_event_id = NULL, calendar_link = NULL, "
            "videocall_reminded_at = NULL, extra_data = COALESCE(extra_data, '{}'::jsonb) - 'videocall_meet', "
            "updated_at = now() WHERE phone = $1 AND videocall_event_id = $2 AND videocall_at = $3 RETURNING phone",
            phone, event_id, old_at)
    except Exception:
        logger.exception("drop_videocall_if_same failed: phone=%s", phone)
        raise
    return row is not None


async def due_call_confirm_alerts(now, until, limit: int = 30) -> list[dict]:
    """Ждут подтверждения звонка, который начнётся в (now, until] — для алерта «не подтвердил»."""
    try:
        rows = await _get_pool().fetch(
            "SELECT phone, whatsapp_name, name, videocall_at, extra_data FROM leads "
            "WHERE extra_data->'call_confirm'->>'estado' = 'pendiente' "
            "  AND COALESCE((extra_data->'call_confirm'->>'alertado')::boolean, false) = false "
            "  AND videocall_at > $1 AND videocall_at <= $2 ORDER BY videocall_at LIMIT $3",
            now, until, limit)
    except Exception:
        logger.exception("due_call_confirm_alerts failed")
        raise
    out = []
    for r in rows:
        d = dict(r)
        if isinstance(d.get("extra_data"), str):
            d["extra_data"] = json.loads(d["extra_data"])
        out.append(d)
    return out


async def mark_videocall_reminded(phone: str) -> None:
    """Отметить, что напоминание о звонке отправлено (идемпотентность — не дублируем)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET videocall_reminded_at = now(), updated_at = now() "
            "WHERE phone = $1",
            phone,
        )
    except Exception:
        logger.exception("mark_videocall_reminded failed: phone=%s", phone)
        raise


async def mark_messages_processed(ids: list) -> int:
    """Пометить сообщения processed=true, processed_at=now(). Вернуть число обновлённых."""
    if not ids:
        return 0
    try:
        rows = await _get_pool().fetch(
            "UPDATE messages SET processed = true, processed_at = now() "
            "WHERE id = ANY($1::uuid[]) RETURNING id",
            ids,
        )
    except Exception:
        logger.exception("mark_messages_processed failed: ids=%s", ids)
        raise
    return len(rows)


async def block_lead(phone: str, reason: str, escort: bool = False) -> None:
    """Заблокировать лида навсегда И перевести в 'lost' — атомарно (одна транзакция).

    Как WF1: manual_until = now()+100 лет (в auto бот не вернётся). Для escort
    инкрементим escort_mention_count (счёт с первого упоминания — баг WF1 исправлен).
    Стадию 'lost' и запись в funnel_events делаем ЗДЕСЬ же, чтобы не было десинхрона
    (заблокирован, но стадия не сменилась). next_followup_at обнуляем (не догоняем).
    """
    escort_sql = (
        "escort_mention_count = COALESCE(escort_mention_count, 0) + 1, " if escort else ""
    )
    pool = _get_pool()
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                current = await conn.fetchval(
                    "SELECT funnel_stage FROM leads WHERE phone = $1 FOR UPDATE", phone
                )
                if current is None:
                    logger.warning("block_lead: лид %s не найден", phone)
                    return
                await conn.execute(
                    "UPDATE leads SET do_not_contact = true, mode = 'manual', "
                    "manual_until = now() + interval '100 years', escalate_reason = $2, "
                    f"{escort_sql}"
                    "funnel_stage = 'lost', next_followup_at = NULL, "
                    "updated_at = now() WHERE phone = $1",
                    phone, reason,
                )
                if current != "lost":
                    await conn.execute(
                        "INSERT INTO funnel_events (lead_phone, from_stage, to_stage, meta) "
                        "VALUES ($1, $2, 'lost', $3)",
                        phone, current, {"reason": reason},
                    )
    except Exception:
        logger.exception("block_lead failed: phone=%s reason=%s", phone, reason)
        raise


async def search_scenarios_by_vector(vector_literal: str, top_k: int = 3) -> list[dict]:
    """RAG: top-K активных сценариев по косинусной близости (pgvector <=>).

    vector_literal — эмбеддинг запроса в формате '[..]'. score = 1 - cosine_distance.
    """
    try:
        # trigger_type IS DISTINCT FROM 'scheduled' — исключаем служебные исходящие
        # сценарии (утренние/фоллоу-ап по таймеру), их берёт планировщик отдельно.
        rows = await _get_pool().fetch(
            "SELECT id, template_es, mode, ai_allowed, blocks_lead, "
            "1 - (embedding <=> $1::vector) AS score "
            "FROM scenarios WHERE embedding IS NOT NULL AND is_active = true "
            "AND trigger_type IS DISTINCT FROM 'scheduled' "
            "ORDER BY embedding <=> $1::vector LIMIT $2",
            vector_literal, top_k,
        )
    except Exception:
        logger.exception("search_scenarios_by_vector failed")
        raise
    return [dict(r) for r in rows]


async def save_outbound(lead_phone: str, text: str, sender: str = "anna") -> None:
    """Сохранить исходящее сообщение бота в messages (processed=true, без external_id).

    НЕ бросает: сообщение уже отправлено лиду, потеря записи в БД не критична и не
    должна прерывать отправку остальных бабблов. Ошибку логируем (единственное место).
    """
    try:
        await _get_pool().execute(
            "INSERT INTO messages (lead_phone, direction, sender, text, processed, processed_at) "
            "VALUES ($1, 'outbound', $2, $3, true, now())",
            lead_phone, sender, text,
        )
    except Exception:
        logger.exception("save_outbound failed (сообщение отправлено, запись не сохранена): "
                         "lead_phone=%s", lead_phone)


async def outbound_text_recent(lead_phone: str, text: str, minutes: int = 30) -> bool:
    """Есть ли в messages такое же исходящее этому лиду за последние N минут (бот или CRM).

    Для сверки эха Wazzup: совпало → это наше сообщение, не ответ Ани с телефона.
    Сбой → True (безопасно: не переводим лида в ручной режим по ошибке БД)."""
    try:
        row = await _get_pool().fetchrow(
            "SELECT 1 FROM messages WHERE lead_phone = $1 AND direction = 'outbound' "
            "AND created_at > now() - make_interval(mins => $3) "
            "AND lower(regexp_replace(btrim(text), '\\s+', ' ', 'g')) = "
            "    lower(regexp_replace(btrim($2), '\\s+', ' ', 'g')) LIMIT 1",
            lead_phone, text, minutes)
    except Exception:
        logger.exception("outbound_text_recent failed: phone=%s", lead_phone)
        return True
    return row is not None


async def link_already_sent(lead_phone: str, url: str) -> bool:
    """Слали ли уже этому лиду исходящее сообщение с этой ссылкой (дедуп ссылок, Layer 2).

    url в messages хранится уже подставленным (sender пишет финальный текст).
    Пустой url → False. Сбой → False (лучше отправить, чем молчать по ошибке БД).
    """
    if not url or not url.strip():
        return False
    try:
        row = await _get_pool().fetchrow(
            "SELECT 1 FROM messages "
            "WHERE lead_phone = $1 AND direction = 'outbound' "
            "AND text LIKE '%' || $2 || '%' LIMIT 1",
            lead_phone, url.strip(),
        )
        return row is not None
    except Exception:
        logger.exception("link_already_sent failed [%s] — считаю не отправленной", lead_phone)
        return False


# ===== Медиа с ивентов (event_media) — фото/видео для отправки ботом =====

async def add_event_media(storage_url: str, storage_path: str, media_type: str,
                          size_bytes: int) -> dict:
    """Добавить медиа с ивента (после загрузки в Storage). Вернуть строку."""
    try:
        row = await _get_pool().fetchrow(
            "INSERT INTO event_media (storage_url, storage_path, media_type, size_bytes) "
            "VALUES ($1, $2, $3, $4) RETURNING *",
            storage_url, storage_path, media_type, size_bytes,
        )
        return dict(row)
    except Exception:
        logger.exception("add_event_media failed")
        raise


async def list_event_media() -> list[dict]:
    """Все медиа с ивентов (для CRM), свежие сверху."""
    try:
        rows = await _get_pool().fetch(
            "SELECT id, storage_url, storage_path, media_type, size_bytes, is_active, created_at "
            "FROM event_media ORDER BY created_at DESC")
        return [dict(r) for r in rows]
    except Exception:
        logger.exception("list_event_media failed")
        raise


async def delete_event_media(media_id: int) -> bool:
    """Удалить медиа по id. Вернуть True если удалили."""
    try:
        res = await _get_pool().execute("DELETE FROM event_media WHERE id = $1", media_id)
        return res.endswith(" 1")
    except Exception:
        logger.exception("delete_event_media failed: id=%s", media_id)
        raise


# Маркеры отправленного медиа в messages — для пер-типового дедупа (не повторяем тип).
# Пишет sender.send_media, читает event_media_sent.
MEDIA_MARKERS = {"image": "[foto ивента отправлено]", "video": "[video ивента отправлено]"}


def media_marker(media_type: str, event_date: str | None = None) -> str | None:
    """Маркер отправленного медиа для дедупа. С event_date — дедуп в рамках КОНКРЕТНОГО
    ивента (вариант B): новый ивент = свежая атмосфера заново, даже если лид получал медиа
    на прошлом. Без даты — легаси-глобальный маркер. None если тип неизвестен."""
    base = MEDIA_MARKERS.get(media_type)
    if not base:
        return None
    return f"{base[:-1]} {event_date}]" if event_date else base  # ...отправлено 2026-08-15]


async def event_media_sent(lead_phone: str, media_type: str,
                           event_date: str | None = None) -> bool:
    """Слали ли уже этому лиду медиа этого типа для ЭТОГО ивента (дедуп — не повторяем).

    event_date задаёт ивент (вар. B): маркер с датой → на новый ивент шлём заново.
    Ищем типовой маркер в исходящих. Сбой → False (лучше отправить, чем молчать по ошибке)."""
    marker = media_marker(media_type, event_date)
    if not marker:
        return False
    try:
        row = await _get_pool().fetchrow(
            "SELECT 1 FROM messages WHERE lead_phone = $1 AND direction = 'outbound' "
            "AND text = $2 LIMIT 1", lead_phone, marker)
        return row is not None
    except Exception:
        logger.exception("event_media_sent failed [%s] type=%s", lead_phone, media_type)
        return False


async def random_event_media(media_type: str, limit: int) -> list[dict]:
    """Активные медиа заданного типа: ОСНОВНОЕ (is_primary) первым, остальные случайно.

    Для видео так гарантируем, что explainer-видео Ани всегда идёт на детальный вопрос
    про ивент (а не случайный клип, если позже добавят атмосферные). Для фото is_primary
    обычно false → чистый random. Пусто если медиа типа нет.
    """
    try:
        rows = await _get_pool().fetch(
            "SELECT storage_url, media_type FROM event_media "
            "WHERE is_active = true AND media_type = $1 "
            "ORDER BY is_primary DESC, random() LIMIT $2",
            media_type, limit)
        return [dict(r) for r in rows]
    except Exception:
        logger.exception("random_event_media failed")
        return []


async def save_photo(lead_phone: str, storage_url: str | None, storage_path: str | None,
                     verdict: str, analysis: dict | None = None,
                     reasons: list | None = None, channel: str = "whatsapp") -> None:
    """Сохранить фото + результат Vision в lead_photos. is_primary если первое фото лида.

    Транзакция с FOR UPDATE на лида: сериализует конкурентные save_photo одного номера,
    иначе два одновременных фото могли бы оба стать is_primary (гонка NOT EXISTS).
    """
    pool = _get_pool()
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                # блокируем строку лида — сериализуем вычисление is_primary
                await conn.execute("SELECT 1 FROM leads WHERE phone = $1 FOR UPDATE", lead_phone)
                has_primary = await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM lead_photos WHERE lead_phone = $1 AND is_primary = true)",
                    lead_phone,
                )
                await conn.execute(
                    "INSERT INTO lead_photos "
                    "(lead_phone, channel, storage_url, storage_path, vision_analyzed, "
                    " vision_analysis, vision_verdict, vision_reasons, received_at, analyzed_at, is_primary) "
                    "VALUES ($1, $2, $3, $4, true, $5, $6, $7, now(), now(), $8)",
                    lead_phone, channel, storage_url, storage_path,
                    analysis or {}, verdict, reasons or [], not has_primary,
                )
    except Exception:
        logger.exception("save_photo failed: lead_phone=%s", lead_phone)
        raise


async def mark_photo_received(phone: str, received: bool) -> None:
    """Отметить leads.photo_received (флаг «фото прислано и одобрено»)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET photo_received = $2, updated_at = now() WHERE phone = $1",
            phone, received,
        )
    except Exception:
        logger.exception("mark_photo_received failed: phone=%s", phone)
        raise


async def claim_photo_received(phone: str) -> bool:
    """Отметить фото одобренным, только если ещё не было. True — отметили сейчас; False — уже было
    (второе нажатие «Подходит» под соцсетью — бот не продолжает второй раз). 2026-11-27."""
    try:
        row = await _get_pool().fetchval(
            "UPDATE leads SET photo_received = true, updated_at = now() "
            "WHERE phone = $1 AND photo_received IS NOT TRUE RETURNING phone", phone)
        return row is not None
    except Exception:
        logger.exception("claim_photo_received failed: phone=%s", phone)
        raise


async def set_foto_pendiente(phone: str) -> None:
    """Фото пограничное (Vision manual): ждет решения человека — extra_data.foto_pendiente (2026-12-07, actions)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
            "|| jsonb_build_object('foto_pendiente', jsonb_build_object('at', now())), updated_at = now() "
            "WHERE phone = $1", phone)
    except Exception:
        logger.exception("set_foto_pendiente failed: phone=%s", phone)
        raise


async def clear_foto_pendiente(phone: str) -> bool:
    """Снять ожидание проверки фото. True — ждали и это нажатие сняло (одна кнопка из трех срабатывает один раз)."""
    try:
        row = await _get_pool().fetchval(
            "UPDATE leads SET extra_data = extra_data - 'foto_pendiente', updated_at = now() "
            "WHERE phone = $1 AND extra_data ? 'foto_pendiente' RETURNING phone", phone)
        return row is not None
    except Exception:
        logger.exception("clear_foto_pendiente failed: phone=%s", phone)
        raise


async def resolve_manual_photos(phone: str, verdict: str) -> int:
    """Решение человека по пограничным фото: manual → ok / retry / reject (карточка CRM перестает спрашивать)."""
    try:
        r = await _get_pool().execute(
            "UPDATE lead_photos SET vision_verdict = $2 WHERE lead_phone = $1 AND vision_verdict = 'manual'",
            phone, verdict)
        return int(r.split()[-1]) if r else 0
    except Exception:
        logger.exception("resolve_manual_photos failed: phone=%s", phone)
        raise


async def set_red_pendiente(phone: str, red: str) -> None:
    """Вместо фото прислал соцсеть — бот ждёт одобрения (extra_data.red_pendiente, 2026-11-27, actions.red_pendiente)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
            "|| jsonb_build_object('red_pendiente', jsonb_build_object('red', $2::text, 'at', now())), "
            "updated_at = now() WHERE phone = $1", phone, red)
    except Exception:
        logger.exception("set_red_pendiente failed: phone=%s", phone)
        raise


async def clear_red_pendiente(phone: str) -> bool:
    """Снять ожидание одобрения соцсети. True — лид ждал (отметка есть, фото ещё нет) и это нажатие сняло ожидание;
    False — уже решили (другая кнопка, второй админ, дабл-клик или фото тем временем одобрено). Один атомарный шаг для
    «Подходит» и «Попросить фото»: сработает только одна из них."""
    try:
        row = await _get_pool().fetchval(
            "UPDATE leads SET extra_data = extra_data - 'red_pendiente', updated_at = now() "
            "WHERE phone = $1 AND extra_data ? 'red_pendiente' AND photo_received IS NOT TRUE RETURNING phone", phone)
        return row is not None
    except Exception:
        logger.exception("clear_red_pendiente failed: phone=%s", phone)
        raise


async def red_pendientes_para_recordar(hours: int, limit: int = 20) -> list[dict]:
    """Ждут одобрения соцсети дольше hours часов, напоминания Ане ещё не было (2026-11-27). Не стоп, не клиенты."""
    try:
        rows = await _get_pool().fetch(
            "SELECT l.phone, l.whatsapp_name, l.name, l.age, l.profession, l.city, l.extra_data "
            f"FROM leads l WHERE l.extra_data ? 'red_pendiente' AND l.photo_received IS NOT TRUE "
            "  AND COALESCE(l.do_not_contact, false) = false "
            "  AND l.extra_data->'red_pendiente'->>'recordado' IS NULL "
            "  AND (l.extra_data->'red_pendiente'->>'at')::timestamptz <= now() - make_interval(hours => $1) "
            f"  AND NOT EXISTS (SELECT 1 FROM bot_whitelist w WHERE {_WL_JOIN}) "
            "ORDER BY l.extra_data->'red_pendiente'->>'at' LIMIT $2", hours, limit)
    except Exception:
        logger.exception("red_pendientes_para_recordar failed")
        raise
    return [dict(r) for r in rows]


async def mark_red_recordado(phone: str) -> None:
    """Напоминание Ане про ожидание соцсети отправлено — второй раз не шлём."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = jsonb_set(extra_data, '{red_pendiente,recordado}', to_jsonb(now())) "
            "WHERE phone = $1 AND extra_data ? 'red_pendiente'", phone)
    except Exception:
        logger.exception("mark_red_recordado failed: phone=%s", phone)
        raise


async def count_recent_photos(phone: str, hours: int = 1) -> int:
    """Сколько фото прислал лид за последние N часов (флуд-защита)."""
    try:
        return await _get_pool().fetchval(
            "SELECT count(*) FROM lead_photos "
            "WHERE lead_phone = $1 AND received_at > now() - make_interval(hours => $2)",
            phone, hours,
        )
    except Exception:
        logger.exception("count_recent_photos failed: phone=%s", phone)
        raise


async def get_scenario_title(scenario_id) -> str | None:
    """Заголовок сценария по id (для reason при блокировке). None если нет/невалидный id."""
    if not isinstance(scenario_id, int):
        return None
    try:
        return await _get_pool().fetchval("SELECT title FROM scenarios WHERE id = $1", scenario_id)
    except Exception:
        logger.exception("get_scenario_title failed: id=%s", scenario_id)
        return None


async def get_scenario_template(scenario_id) -> str | None:
    """template_es сценария по id (для фото retry/reject — детерминированный текст)."""
    if not isinstance(scenario_id, int):
        return None
    try:
        return await _get_pool().fetchval("SELECT template_es FROM scenarios WHERE id = $1", scenario_id)
    except Exception:
        logger.exception("get_scenario_template failed: id=%s", scenario_id)
        return None


async def get_scenario_row(scenario_id) -> dict | None:
    """Строка сценария по id (для роутинга: холодный лид + №51 → крючок №2)."""
    if not isinstance(scenario_id, int):
        return None
    try:
        r = await _get_pool().fetchrow(
            "SELECT id, template_es, mode, ai_allowed, blocks_lead FROM scenarios WHERE id = $1",
            scenario_id)
    except Exception:
        logger.exception("get_scenario_row failed: id=%s", scenario_id)
        return None
    return dict(r) if r else None


async def is_whitelisted(phone: str) -> bool:
    """Есть ли номер в bot_whitelist (бот для него молчит). Сравнение по канону:
    запись 'wa_52…' срабатывает для входящего 'wa_521…' и наоборот."""
    variants = phone_variants(phone)
    if not variants:
        return False
    try:
        row = await _get_pool().fetchrow(
            "SELECT 1 FROM bot_whitelist WHERE phone = ANY($1::text[])", variants)
    except Exception:
        logger.exception("is_whitelisted failed: phone=%s", phone)
        raise
    return row is not None


# Причины whitelist, при которых бот молчит БЕЗ алерта Ане: это личная база-рассылка
# Anna (вейтлисты/ручные переписки), а не VIP-клиент агентства. Для VIP (прочий/пустой
# reason) алерт «написал клиент» остаётся. Так один механизм whitelist обслуживает оба
# случая, различая их по reason.
WHITELIST_NO_ALERT_REASONS = frozenset({"personal_contact"})


async def whitelist_no_alert(phone: str) -> bool:
    """True, если номер в whitelist с reason из WHITELIST_NO_ALERT_REASONS (тишина без алерта).

    Сбой → False (безопаснее оставить алерт, чем проглотить его по ошибке БД).
    Если номер лежит в двух формах с разными reason — тишина только когда ВСЕ записи
    personal_contact (VIP-алерт не глушим)."""
    variants = phone_variants(phone)
    if not variants:
        return False
    try:
        rows = await _get_pool().fetch(
            "SELECT reason FROM bot_whitelist WHERE phone = ANY($1::text[])", variants)
    except Exception:
        logger.exception("whitelist_no_alert failed: phone=%s", phone)
        return False
    return bool(rows) and all(r["reason"] in WHITELIST_NO_ALERT_REASONS for r in rows)


def _wa_phone(phone: str) -> str:
    """Нормализовать телефон в бизнес-ключ 'wa_<digits>' (как в normalize.py).

    Принимает любой формат: '+7 963 537-88-80', '79635378880', 'wa_79635378880'.
    Убираем все нецифры (буквы 'wa' тоже) → префикс 'wa_'. Так add/remove пишут
    ровно тот ключ, по которому ищет is_whitelisted. Пустой/бесцифровой вход →
    ValueError (иначе в whitelist попадёт мусорный ключ 'wa_', который ни с чем
    не совпадёт — вызывающий код должен узнать об ошибке).
    """
    # Лид из Telegram ('tg_<user_id>') — ключ как есть, не номер (2026-11-25).
    if is_tg(phone):
        return phone.strip()
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        raise ValueError(f"Невозможно нормализовать телефон: {phone!r}")
    return "wa_" + digits


async def add_to_whitelist(phone: str, reason: str, added_by: str) -> None:
    """Добавить номер в bot_whitelist (бот замолчит, VIP ведёт Аня лично).

    Повторное добавление того же номера не падает — обновляет reason/added_by
    (ON CONFLICT). Телефон канонизируется (мексиканский → 'wa_521…'). Если номер уже
    лежит в другой форме (старый импорт 'wa_52…') — обновляем ТУ запись, пару не создаём.
    """
    key = canonical_phone(phone)
    if not key:
        raise ValueError(f"Невозможно нормализовать телефон: {phone!r}")
    try:
        existing = await _get_pool().fetchval(
            "SELECT phone FROM bot_whitelist WHERE phone = ANY($1::text[]) "
            "ORDER BY (phone = $2) DESC LIMIT 1", phone_variants(key), key)
        if existing:
            key = existing
        await _get_pool().execute(
            "INSERT INTO bot_whitelist (phone, reason, added_by) VALUES ($1, $2, $3) "
            "ON CONFLICT (phone) DO UPDATE SET reason = EXCLUDED.reason, "
            "added_by = EXCLUDED.added_by, added_at = now()",
            key, reason, added_by,
        )
    except Exception:
        logger.exception("add_to_whitelist failed: phone=%s", key)
        raise
    logger.info("whitelist: добавлен %s (by=%s, reason=%s)", key, added_by, reason)


async def remove_from_whitelist(phone: str) -> None:
    """Убрать номер из bot_whitelist (бот снова отвечает). Удаляются ВСЕ формы номера
    (wa_52…/wa_521…), иначе оставшаяся пара продолжала бы глушить бота."""
    key = canonical_phone(phone)
    if not key:
        raise ValueError(f"Невозможно нормализовать телефон: {phone!r}")
    try:
        result = await _get_pool().execute(
            "DELETE FROM bot_whitelist WHERE phone = ANY($1::text[])", phone_variants(key))
    except Exception:
        logger.exception("remove_from_whitelist failed: phone=%s", key)
        raise
    # execute() возвращает 'DELETE <n>' — не врём в лог, если удалять было нечего.
    if result == "DELETE 0":
        logger.warning("whitelist: телефон не найден при удалении: %s", key)
    else:
        logger.info("whitelist: удалён %s", key)


async def list_whitelist(limit: int = 100) -> list[dict]:
    """Текущий whitelist (для /whitelist_list менеджер-бота), новые сверху."""
    try:
        rows = await _get_pool().fetch(
            "SELECT phone, reason, added_by, added_at FROM bot_whitelist "
            "ORDER BY added_at DESC LIMIT $1",
            limit,
        )
    except Exception:
        logger.exception("list_whitelist failed")
        raise
    return [dict(r) for r in rows]


# ===== Тестовые bypass-номера (мини-CRM) — управление без деплоя/SSH =====
# Дополняют settings.silent_bypass_set (ENV, требует рестарта) — этот список живёт в
# app_settings (JSON), правится через /api/mini/test-numbers и подхватывается СРАЗУ,
# без рестарта. Объединяются (union), не заменяют друг друга — см. main.py.
_TEST_BYPASS_KEY = "test_bypass_phones"


async def get_test_bypass_phones() -> list[dict]:
    """[{"phone": "wa_...", "label": "Мила"}, ...]. Сбой/пусто → []."""
    try:
        raw = await get_setting(_TEST_BYPASS_KEY)
        return json.loads(raw) if raw else []
    except Exception:
        logger.exception("get_test_bypass_phones failed")
        return []


async def bypass_phone_set() -> frozenset[str]:
    """Все тестовые bypass-номера по канону: ENV (SILENT_BYPASS_PHONES) ∪ мини-CRM.

    Единая точка для ответов (main) и исключения из рассылок (scheduler). Сбой чтения
    CRM-списка → только ENV (get_test_bypass_phones сам ловит ошибки)."""
    from phones import canonical_set
    crm = [i.get("phone") for i in await get_test_bypass_phones()]
    return settings.silent_bypass_set | canonical_set(crm)


# ── Скрытые в CRM (владелица 2026-11-29: «убери тестовых из CRM», «старых клиентов WhatsApp — в отдельную
# вкладку»). Пометка в extra_data.crm_oculto (схема не меняется): 'test' — тестовые номера, не видны нигде в CRM
# (списки, доска, задачи, созвоны, сделки, отчёты, сводки); 'archivo_wa' — старые лиды WhatsApp (до запуска
# Telegram 2026-11-27): не в рабочих списках, но в отчётах, поиске и подсказке дублей остаются, свой раздел.
CRM_OCULTO_TEST = "test"
CRM_TEST_VISIBLES_KEY = "crm_test_visibles"
CRM_OCULTO_ARCHIVO = "archivo_wa"


def _oculto(a: str) -> str:
    return f"COALESCE({a}.extra_data->>'crm_oculto', '')"


def sql_no_test(a: str = "l") -> str:
    """Условие: лид не тестовый (для отчётов, задач, созвонов, сделок — архив WhatsApp в них остаётся)."""
    return f"{_oculto(a)} <> '{CRM_OCULTO_TEST}'"


def sql_trabajo(a: str = "l") -> str:
    """Условие: лид в рабочих списках CRM — не тестовый и не в архиве WhatsApp."""
    return f"{_oculto(a)} = ''"


def sql_archivo(a: str = "l") -> str:
    return f"{_oculto(a)} = '{CRM_OCULTO_ARCHIVO}'"


def sql_no_test_phone(col: str) -> str:
    """Для таблиц без leads в запросе (deals, funnel_events, lead_calls): номер не тестового лида."""
    return (f"NOT EXISTS (SELECT 1 FROM leads lt WHERE lt.phone = {col} "
            f"AND {_oculto('lt')} = '{CRM_OCULTO_TEST}')")


async def sacar_de_archivo(phone: str) -> bool:
    """Лид из «Старых клиентов» снова в работе (команда завела его номер через «+ Лид»). True — был в архиве."""
    try:
        r = await _get_pool().execute(
            "UPDATE leads SET extra_data = extra_data - 'crm_oculto', updated_at = now() "
            "WHERE phone = $1 AND extra_data->>'crm_oculto' = $2", phone, CRM_OCULTO_ARCHIVO)
    except Exception:
        logger.exception("sacar_de_archivo failed: phone=%s", phone)
        raise
    return r.endswith(" 1")


async def sync_test_flags() -> int:
    """Пометка 'test' ровно у тестовых номеров (список «Тест» в CRM и ENV): новый тестовый — скрыть, убрали из
    списка — вернуть. Лид, удаленный кнопкой «Сбросить» и созданный заново, получит пометку на следующем тике.
    Вернуть, сколько строк поменялось."""
    # тестовые, которых в CRM видно (владелица 2026-12-02: Аня и Рита пишут боту — «чтобы в CRM все пришло»):
    # app_settings crm_test_visibles — JSON-список номеров; поменять можно без выкладки
    visibles: set[str] = set()
    try:
        raw = (await get_settings([CRM_TEST_VISIBLES_KEY])).get(CRM_TEST_VISIBLES_KEY)
        visibles = {canonical_phone(x) for x in (json.loads(raw) if raw else []) if canonical_phone(x)}
    except (ValueError, TypeError):
        logger.error("crm_test_visibles: битый JSON — все тестовые скрыты")
    phones = sorted(set(await bypass_phone_set()) - visibles)
    pool = _get_pool()
    try:
        a = await pool.execute(
            "UPDATE leads SET extra_data = jsonb_set(COALESCE(extra_data, '{}'::jsonb), '{crm_oculto}', to_jsonb($2::text)), "
            f"updated_at = now() WHERE {sql_canonical('phone')} = ANY($1::text[]) "
            f"AND COALESCE(extra_data->>'crm_oculto', '') <> $2", phones, CRM_OCULTO_TEST)
        b = await pool.execute(
            "UPDATE leads SET extra_data = extra_data - 'crm_oculto', updated_at = now() "
            f"WHERE extra_data->>'crm_oculto' = $2 AND NOT ({sql_canonical('phone')} = ANY($1::text[]))",
            phones, CRM_OCULTO_TEST)
    except Exception:
        logger.exception("sync_test_flags failed")
        raise
    return int(a.split()[-1]) + int(b.split()[-1])


async def add_test_bypass_phone(phone: str, label: str) -> list[dict]:
    """Добавить/обновить тестовый номер (по телефону — апсерт). Вернуть новый список."""
    key = canonical_phone(phone)
    if not key:
        raise ValueError(f"Невозможно нормализовать телефон: {phone!r}")
    items = await get_test_bypass_phones()
    items = [i for i in items if canonical_phone(i.get("phone")) != key]
    items.append({"phone": key, "label": (label or "").strip()})
    await set_setting(_TEST_BYPASS_KEY, json.dumps(items, ensure_ascii=False))
    return items


async def remove_test_bypass_phone(phone: str) -> list[dict]:
    """Убрать тестовый номер из bypass-списка. Вернуть новый список."""
    key = canonical_phone(phone)
    if not key:
        raise ValueError(f"Невозможно нормализовать телефон: {phone!r}")
    items = [i for i in await get_test_bypass_phones() if canonical_phone(i.get("phone")) != key]
    await set_setting(_TEST_BYPASS_KEY, json.dumps(items, ensure_ascii=False))
    return items


async def reset_lead_history(phone: str) -> bool:
    """Снести лида и ВСЮ его историю (messages/lead_photos/funnel_events/lead_notes/…
    — ON DELETE CASCADE на leads.phone) — «с чистого листа» для тестового номера.
    Вернуть True если что-то реально удалили (был лид), False если его и не было
    (уже чисто — не ошибка)."""
    key = _wa_phone(phone)
    try:
        result = await _get_pool().execute("DELETE FROM leads WHERE phone = $1", key)
    except Exception:
        logger.exception("reset_lead_history failed: phone=%s", key)
        raise
    deleted = result != "DELETE 0"
    logger.info("reset_lead_history: %s (deleted=%s)", key, deleted)
    return deleted


# ===== Менеджер-бот: takeover / release / список лидов (блок 11) =====

async def set_manual(phone: str) -> bool:
    """Takeover: mode='manual', manual_until=NULL (бессрочно) — бот молчит, ведёт Аня.

    manual_until=NULL трактуется filters._manual_active как активный бессрочный manual
    (в отличие от block_lead, где ставится now()+100 лет). Возврат — найден ли лид.
    """
    try:
        row = await _get_pool().fetchrow(
            "UPDATE leads SET mode = 'manual', manual_until = NULL, updated_at = now() "
            "WHERE phone = $1 RETURNING phone",
            phone,
        )
    except Exception:
        logger.exception("set_manual failed: phone=%s", phone)
        raise
    found = row is not None
    logger.info("takeover: %s → manual (найден=%s)", phone, found)
    return found


async def set_handoff(phone: str, reason: str) -> None:
    """Бот передал лида человеку (английский, просит звонок, вопрос про спутницу): почему и когда —
    extra_data.handoff (CRM показывает «Бот передал: …», пока ему не ответили). 2026-11-26."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
            "|| jsonb_build_object('handoff', jsonb_build_object('reason', $2::text, 'at', now())) "
            "WHERE phone = $1", phone, reason)
    except Exception:
        logger.exception("set_handoff failed: phone=%s", phone)
        raise


async def last_message_direction(phone: str) -> str | None:
    """Направление последнего сообщения лида (inbound/outbound) — «ждёт ли ответа» в карточке CRM."""
    try:
        return await _get_pool().fetchval(
            "SELECT direction FROM messages WHERE lead_phone = $1 ORDER BY created_at DESC LIMIT 1", phone)
    except Exception:
        logger.exception("last_message_direction failed: phone=%s", phone)
        raise


async def set_source_campaign_if_empty(phone: str, code: str) -> bool:
    """Источник лида (метка ссылки) — только если еще не записан: первый «Старт» решает (2026-11-28)."""
    try:
        row = await _get_pool().fetchrow(
            "UPDATE leads SET source_campaign = $2, updated_at = now() "
            "WHERE phone = $1 AND (source_campaign IS NULL OR source_campaign = '') RETURNING phone", phone, code)
    except Exception:
        logger.exception("set_source_campaign_if_empty failed: phone=%s", phone)
        raise
    return row is not None


async def source_counts() -> dict[str, dict]:
    """По каждой метке источника: лидов всего и за 30 дней, со звонком, купили (раздел «Ссылки» в CRM)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT l.source_campaign AS code, count(*) AS leads, "
            " count(*) FILTER (WHERE l.created_at > now() - interval '30 days') AS leads30, "
            " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM lead_calls c WHERE c.lead_phone = l.phone "
            "   AND c.outcome IS NOT NULL AND c.outcome NOT IN ('no_show', 'rescheduled'))) AS calls, "
            " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM deals d WHERE d.lead_phone = l.phone "
            "   AND d.status = 'won')) AS won "
            f"FROM leads l WHERE COALESCE(l.source_campaign, '') <> '' AND {sql_no_test('l')} GROUP BY 1")
    except Exception:
        logger.exception("source_counts failed")
        raise
    return {r["code"]: {k: int(r[k]) for k in ("leads", "leads30", "calls", "won")} for r in rows}


async def pipeline_leads(stages: list[str], limit: int = 50,
                         active_days: int | None = None, without_open_deal: bool = False) -> tuple[list[dict], int]:
    """Воронка CRM (2026-11-26): лиды этих этапов, свежие сверху (до limit) и сколько их всего.
    Клиентов из списка тоже показываем: «Купил» часто уже в клиентах.
    active_days — только те, у кого было движение за эти дни (для «Новых»: 1300 старых из WhatsApp
    не забивают колонку, 2026-11-27)."""
    sql_where = f"WHERE l.funnel_stage = ANY($1::text[]) AND {sql_trabajo()}"   # без тестовых и архива WhatsApp
    if without_open_deal:
        # после звонка продажа ведется в «Сделках»: лид с открытой сделкой с доски лидов уходит
        # кроме тех, у кого звонок еще впереди (перенесли, не пришел — созвона по сути не было), ревью 2026-11-28
        sql_where += (" AND (l.videocall_at > now() OR NOT EXISTS (SELECT 1 FROM deals d WHERE d.lead_phone = l.phone "
                      "AND d.status = ANY('{open,proposal,contract,deferred}'::text[])))")
    if active_days:
        # last_inbound_at — когда лид писал (last_message_at не заполняется); заведённый руками — по созданию
        sql_where += (f" AND GREATEST(l.last_inbound_at, l.created_at) > "
                      f"now() - interval '{int(active_days)} days'")
    try:
        pool = _get_pool()
        rows = await pool.fetch(_LEADS_SELECT + f"{sql_where} ORDER BY {_LEADS_SORT_SQL['recent']} LIMIT $2",
                                list(stages), limit)
        total = await pool.fetchval(f"SELECT count(*) FROM leads l {sql_where}", list(stages))
    except Exception:
        logger.exception("pipeline_leads failed: stages=%s", stages)
        raise
    return [dict(r) for r in rows], int(total or 0)


async def report_month(start, end) -> dict:
    """Месячный отчёт CRM (2026-11-26): сырые цифры за [start, end). Созвоны (lead_calls) — если таблица есть."""
    pool = _get_pool()
    out: dict = {}
    try:
        out["leads"] = dict(await pool.fetchrow(
            "SELECT count(*) AS total, count(*) FILTER (WHERE phone LIKE 'tg\\_%') AS telegram "
            f"FROM leads WHERE created_at >= $1 AND created_at < $2 AND {sql_no_test('leads')}", start, end))
        out["reached"] = {r["to_stage"]: int(r["n"]) for r in await pool.fetch(
            "SELECT to_stage, count(DISTINCT lead_phone) AS n FROM funnel_events "
            f"WHERE changed_at >= $1 AND changed_at < $2 AND {sql_no_test_phone('funnel_events.lead_phone')} "
            "GROUP BY to_stage", start, end)}
        # купили — разные лиды (event_attended и client_agency у одного лида — одна покупка)
        out["bought"] = await pool.fetchval(
            "SELECT count(DISTINCT lead_phone) FROM funnel_events WHERE to_stage IN ('client_agency','event_attended') "
            f"AND changed_at >= $1 AND changed_at < $2 AND {sql_no_test_phone('funnel_events.lead_phone')}", start, end)
        out["days_to_buy"] = await pool.fetchval(
            "SELECT avg(EXTRACT(epoch FROM fe.changed_at - l.created_at) / 86400) FROM funnel_events fe "
            "JOIN leads l ON l.phone = fe.lead_phone WHERE fe.to_stage IN ('client_agency','event_attended') "
            f"AND fe.changed_at >= $1 AND fe.changed_at < $2 AND {sql_no_test('l')}", start, end)
        has_calls = await pool.fetchval("SELECT to_regclass('public.lead_calls') IS NOT NULL")
        if has_calls:
            out["calls"] = {(r["outcome"] or "none"): int(r["n"]) for r in await pool.fetch(
                "SELECT outcome, count(*) AS n FROM lead_calls WHERE call_at >= $1 AND call_at < $2 "
                f"AND {sql_no_test_phone('lead_calls.lead_phone')} GROUP BY outcome", start, end)}
            out["by_manager"] = [dict(r) for r in await pool.fetch(
                "SELECT COALESCE(created_by, '—') AS name, count(*) AS calls, "
                "count(*) FILTER (WHERE outcome = 'bought') AS bought FROM lead_calls "
                f"WHERE call_at >= $1 AND call_at < $2 AND {sql_no_test_phone('lead_calls.lead_phone')} "
                "GROUP BY 1 ORDER BY 2 DESC", start, end)]
            calls_union = ("SELECT lead_phone, outcome_reason AS reason, amount, outcome FROM lead_calls "
                           "WHERE call_at >= $1 AND call_at < $2 AND outcome IS NOT NULL UNION ALL ")
        else:
            out["calls"], out["by_manager"] = {}, []
            calls_union = ""
        # итоги сделок: из созвонов, из воронки (перенос в «Купил» / «Не купил») и из extra_data.deal
        # (сумму или причину дописали, а этап не менялся — события воронки тогда нет)
        deals = calls_union + (
            "SELECT lead_phone, meta->>'reason' AS reason, NULLIF(meta->>'amount','')::numeric AS amount, "
            "CASE WHEN to_stage = 'lost' THEN 'not_bought' ELSE 'bought' END AS outcome FROM funnel_events "
            "WHERE to_stage IN ('lost','client_agency','event_attended') AND changed_at >= $1 AND changed_at < $2 "
            "UNION ALL SELECT phone, extra_data->'deal'->>'reason', NULLIF(extra_data->'deal'->>'amount','')::numeric, "
            "extra_data->'deal'->>'result' FROM leads WHERE extra_data ? 'deal' "
            "AND (extra_data->'deal'->>'at')::timestamptz >= $1 AND (extra_data->'deal'->>'at')::timestamptz < $2")
        out["reasons"] = [dict(r) for r in await pool.fetch(
            f"SELECT reason, count(DISTINCT lead_phone) AS n FROM ({deals}) d WHERE outcome = 'not_bought' "
            f"AND reason IS NOT NULL AND reason <> '' AND {sql_no_test_phone('d.lead_phone')} "
            "GROUP BY reason ORDER BY 2 DESC LIMIT 10", start, end)]
        out["amount"] = await pool.fetchval(
            f"SELECT COALESCE(sum(a), 0) FROM (SELECT lead_phone, max(amount) AS a FROM ({deals}) d "
            f"WHERE outcome = 'bought' AND {sql_no_test_phone('d.lead_phone')} GROUP BY lead_phone) x", start, end)
    except Exception:
        logger.exception("report_month failed: %s..%s", start, end)
        raise
    return out


async def report_trend(since) -> list[dict]:
    """Лиды и покупки по месяцам с since (для строки «по месяцам» в отчёте)."""
    try:
        rows = await _get_pool().fetch(
            # месяцы по Мехико (как в отчёте): границы — местная полночь 1-го числа
            "SELECT to_char(m, 'YYYY-MM') AS month, "
            "(SELECT count(*) FROM leads WHERE created_at >= (m AT TIME ZONE 'America/Mexico_City') "
            f" AND created_at < ((m + interval '1 month') AT TIME ZONE 'America/Mexico_City') AND {sql_no_test('leads')}) AS leads, "
            "(SELECT count(DISTINCT lead_phone) FROM funnel_events WHERE to_stage IN ('client_agency','event_attended') "
            " AND changed_at >= (m AT TIME ZONE 'America/Mexico_City') "
            " AND changed_at < ((m + interval '1 month') AT TIME ZONE 'America/Mexico_City') "
            f" AND {sql_no_test_phone('funnel_events.lead_phone')}) AS bought "
            "FROM generate_series(date_trunc('month', $1::timestamptz AT TIME ZONE 'America/Mexico_City'), "
            "date_trunc('month', now() AT TIME ZONE 'America/Mexico_City'), interval '1 month') m "
            "ORDER BY m", since)
    except Exception:
        logger.exception("report_trend failed")
        raise
    return [dict(r) for r in rows]


async def set_deal(phone: str, deal: dict) -> None:
    """Итог сделки из CRM (купил / не купил, сумма, причина) → extra_data.deal (без новой колонки)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) || jsonb_build_object('deal', $2::jsonb), "
            "updated_at = now() WHERE phone = $1", phone, deal)
    except Exception:
        logger.exception("set_deal failed: phone=%s", phone)
        raise


async def count_manual_leads() -> int:
    """Сколько лидов сейчас в ручном режиме (ведёт Аня): mode='manual', срок не истёк.
    Заблокированных навсегда (do_not_contact) не считаем — их никто не ведёт."""
    try:
        return await _get_pool().fetchval(
            "SELECT count(*) FROM leads WHERE mode = 'manual' "
            "AND (manual_until IS NULL OR manual_until > now()) "
            f"AND COALESCE(do_not_contact, false) = false AND {sql_trabajo('leads')}"
        )
    except Exception:
        logger.exception("count_manual_leads failed")
        raise


async def set_settings_atomic(values: dict[str, str], conn=None) -> None:
    """Записать несколько ключей app_settings одной транзакцией (включение бота, 2026-10-26)."""
    async def _write(c):
        async with c.transaction():
            for key, value in values.items():
                await c.execute(
                    "INSERT INTO app_settings (key, value, updated_at) VALUES ($1, $2, now()) "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                    key, value)
    try:
        if conn is not None:
            await _write(conn)
        else:
            async with _get_pool().acquire() as c:
                await _write(c)
    except Exception:
        logger.exception("set_settings_atomic failed: keys=%s", list(values))
        raise
    logger.info("app_settings (одной транзакцией): %s", values)


async def activate_live(live_iso: str, live_key: str, from_key: str) -> bool:
    """Включение бота одной транзакцией (2026-10-26): если bot_paused = '1' — bot_paused = '0',
    live_key = live_iso, from_key = момент начала паузы (updated_at ключа). Иначе ничего. True —
    включили мы. Строка bot_paused блокируется (FOR UPDATE): параллельные включения не пересекутся."""
    try:
        async with _get_pool().acquire() as c:
            async with c.transaction():
                row = await c.fetchrow(
                    "SELECT value, updated_at FROM app_settings WHERE key = 'bot_paused' FOR UPDATE")
                if row is None or row["value"] != "1":
                    return False
                for key, value in (("bot_paused", "0"), (live_key, live_iso),
                                   (from_key, row["updated_at"].isoformat())):
                    await c.execute(
                        "INSERT INTO app_settings (key, value, updated_at) VALUES ($1, $2, now()) "
                        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                        key, value)
    except Exception:
        logger.exception("activate_live failed")
        raise
    logger.info("app_settings: бот включён, %s = %s", live_key, live_iso)
    return True


async def claim_unprocessed(ids: list) -> set:
    """Атомарно пометить обработанными только ещё не обработанные (вебхук и склейка не закроют
    одно сообщение дважды, ревью 2026-10-26). Вернуть id, которые пометили мы."""
    if not ids:
        return set()
    try:
        rows = await _get_pool().fetch(
            "UPDATE messages SET processed = true, processed_at = now() "
            "WHERE id = ANY($1::uuid[]) AND COALESCE(processed, false) = false RETURNING id", ids)
    except Exception:
        logger.exception("claim_unprocessed failed: ids=%s", ids)
        raise
    return {r["id"] for r in rows}


async def setting_updated_at(key: str):
    """Когда ключ app_settings менялся последний раз (None — ключа нет)."""
    try:
        return await _get_pool().fetchval("SELECT updated_at FROM app_settings WHERE key = $1", key)
    except Exception:
        logger.exception("setting_updated_at failed: key=%s", key)
        raise


async def claim_setting(key: str, value: str) -> bool:
    """Поставить key = value, только если там другое значение (или ключа нет). True — поставили мы:
    флаг «уже сделано» без гонки двух процессов (список при включении — один раз)."""
    try:
        row = await _get_pool().fetchrow(
            "INSERT INTO app_settings (key, value, updated_at) VALUES ($1, $2, now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now() "
            "WHERE app_settings.value IS DISTINCT FROM EXCLUDED.value RETURNING key",
            key, value)
    except Exception:
        logger.exception("claim_setting failed: key=%s", key)
        raise
    return row is not None


async def unanswered_before(since, until) -> list[dict]:
    """Лиды, у которых последнее входящее в [since, until) и после него нет исходящего (кроме
    автоприветствия WhatsApp): phone, last_in, n, manual. Без whitelist и do_not_contact
    (решение владелицы 2026-10-26: им бот и так не пишет). Тестовые номера отсекает вызывающий."""
    try:
        rows = await _get_pool().fetch(
            # время сообщения — по Wazzup (meta.received_at), как граница в main (ревью)
            "WITH m AS (SELECT lead_phone, CASE WHEN meta->>'received_at' ~ '^\\d{4}-\\d{2}-\\d{2}T' "
            "                  THEN (meta->>'received_at')::timestamptz ELSE created_at END AS t "
            "           FROM messages WHERE direction = 'inbound' AND created_at >= $1), "
            "     li AS (SELECT lead_phone, max(t) AS last_in, count(*) AS n FROM m GROUP BY lead_phone) "
            "SELECT l.phone, li.last_in, li.n, "
            "       (l.mode = 'manual' AND (l.manual_until IS NULL OR l.manual_until > now())) AS manual "
            "FROM li JOIN leads l ON l.phone = li.lead_phone "
            f"LEFT JOIN bot_whitelist w ON {_WL_JOIN} "
            "WHERE li.last_in < $2 AND w.phone IS NULL AND COALESCE(l.do_not_contact, false) = false "
            "  AND NOT EXISTS (SELECT 1 FROM messages o WHERE o.lead_phone = l.phone "
            "                  AND o.direction = 'outbound' AND o.created_at > li.last_in "
            "                  AND COALESCE(o.meta->>'source', '') <> 'auto_greeting') "
            "ORDER BY li.last_in DESC",
            since, until)
    except Exception:
        logger.exception("unanswered_before failed")
        raise
    return [dict(r) for r in rows]


async def inbound_since(since) -> list[dict]:
    """Входящие от лидов после since, по лиду: phone, name, n (сводка «пауза»).

    Только после включения паузы (updated_at ключа bot_paused): до неё бот ещё отвечал.
    Без whitelist (клиенты/личные контакты — бот им и так не пишет), без do_not_contact
    и без лидов в активном ручном режиме (их и так ведёт Аня)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT l.phone, COALESCE(l.whatsapp_name, l.name) AS name, count(*) AS n "
            "FROM messages m JOIN leads l ON l.phone = m.lead_phone "
            f"LEFT JOIN bot_whitelist w ON {_WL_JOIN} "
            "WHERE m.direction = 'inbound' AND m.created_at > $1 "
            "  AND m.created_at > COALESCE((SELECT updated_at FROM app_settings "
            "                               WHERE key = 'bot_paused'), $1) "
            "  AND w.phone IS NULL AND COALESCE(l.do_not_contact, false) = false "
            "  AND NOT (l.mode = 'manual' AND (l.manual_until IS NULL OR l.manual_until > now())) "
            "GROUP BY l.phone, COALESCE(l.whatsapp_name, l.name) "
            "ORDER BY max(m.created_at) DESC",
            since,
        )
    except Exception:
        logger.exception("inbound_since failed")
        raise
    return [dict(r) for r in rows]


async def set_auto(phone: str) -> bool:
    """Release: mode='auto', manual_until=NULL — бот снова отвечает. Возврат — найден ли лид."""
    try:
        row = await _get_pool().fetchrow(
            "UPDATE leads SET mode = 'auto', manual_until = NULL, updated_at = now(), "
            # «Вернуть боту» снимает и ожидание одобрения соцсети (иначе лид завис бы в тишине, 2026-11-27)
            "extra_data = COALESCE(extra_data, '{}'::jsonb) - 'red_pendiente' "
            "WHERE phone = $1 RETURNING phone",
            phone,
        )
    except Exception:
        logger.exception("set_auto failed: phone=%s", phone)
        raise
    found = row is not None
    logger.info("release: %s → auto (найден=%s)", phone, found)
    return found


async def list_active_leads(limit: int = 15, stage: str | None = None) -> list[dict]:
    """Активные лиды для /leads: свежие сверху (по last_inbound_at). Опц. фильтр по стадии.

    Без stage — все стадии из funnel.ACTIVE_STAGES. NULLS LAST: у кого нет времени
    входящего — в конце.
    """
    try:
        if stage:
            rows = await _get_pool().fetch(
                "SELECT phone, whatsapp_name, name, funnel_stage, mode, last_inbound_at "
                "FROM leads WHERE funnel_stage = $1 "
                "ORDER BY last_inbound_at DESC NULLS LAST LIMIT $2",
                stage, limit,
            )
        else:
            rows = await _get_pool().fetch(
                "SELECT phone, whatsapp_name, name, funnel_stage, mode, last_inbound_at "
                "FROM leads WHERE funnel_stage = ANY($1::text[]) "
                "ORDER BY last_inbound_at DESC NULLS LAST LIMIT $2",
                list(funnel.ACTIVE_STAGES), limit,
            )
    except Exception:
        logger.exception("list_active_leads failed: stage=%s limit=%s", stage, limit)
        raise
    return [dict(r) for r in rows]


async def get_lead_photos(phone: str, limit: int = 10) -> list[dict]:
    """ПОСЛЕДНИЕ limit фото лида (public URL) для карточки менеджер-бота, старые → новые.

    Только строки с непустым storage_url (есть что показать). vision_verdict —
    для подписи под фото (ok/reject/manual).

    ИСПРАВЛЕНО (2026-08-06): тот же баг, что был в get_conversation_history — плоский
    `ORDER BY received_at ASC LIMIT N` при лиде с >N фото отдавал САМЫЕ СТАРЫЕ фото,
    не последние. Аню звали посмотреть konkретное новое фото (verdict='manual') —
    а в карточке его не было видно. Подзапрос: берём последние N по DESC, потом
    пересортировка ASC для отдачи (порядок в ответе не меняется, меняется выборка).
    """
    try:
        rows = await _get_pool().fetch(
            "SELECT * FROM ("
            "  SELECT storage_url, vision_verdict, received_at FROM lead_photos "
            "  WHERE lead_phone = $1 AND storage_url IS NOT NULL "
            "  ORDER BY received_at DESC LIMIT $2"
            ") AS recent ORDER BY received_at ASC",
            phone, limit,
        )
    except Exception:
        logger.exception("get_lead_photos failed: phone=%s", phone)
        raise
    return [dict(r) for r in rows]


async def touch_last_inbound(phone: str) -> None:
    """Обновить last_inbound_at=now() (метка для фоллоу-апов)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET last_inbound_at = now(), updated_at = now() WHERE phone = $1",
            phone,
        )
    except Exception:
        logger.exception("touch_last_inbound failed: phone=%s", phone)
        raise


async def set_funnel_stage(phone: str, to_stage: str, meta: dict | None = None) -> bool:
    """Сменить стадию воронки лида атомарно (в одной транзакции).

    Если стадия РЕАЛЬНО меняется:
      - UPDATE leads.funnel_stage
      - INSERT funnel_events(from_stage, to_stage, meta)
      - проставить next_followup_at по funnel.FOLLOWUP_FIRST_DELAY_HOURS
        (или NULL для NO_FOLLOWUP_STAGES) и сбросить followup_sent_count=0
    Если стадия та же — ничего не делаем (не плодим funnel_events). Вернуть: менялось ли.
    """
    if to_stage not in funnel.FUNNEL_STAGES:
        raise ValueError(f"Неизвестная стадия воронки: {to_stage!r}")

    pool = _get_pool()
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                current = await conn.fetchval(
                    "SELECT funnel_stage FROM leads WHERE phone = $1 FOR UPDATE", phone
                )
                if current is None:
                    logger.warning("set_funnel_stage: лид %s не найден", phone)
                    return False
                if current == to_stage:
                    return False  # без изменения — не логируем событие

                # next_followup_at: для no-followup стадий NULL, иначе now()+delay
                if to_stage in funnel.NO_FOLLOWUP_STAGES:
                    await conn.execute(
                        "UPDATE leads SET funnel_stage = $1, next_followup_at = NULL, "
                        "followup_sent_count = 0, updated_at = now() WHERE phone = $2",
                        to_stage, phone,
                    )
                else:
                    hours = funnel.FOLLOWUP_FIRST_DELAY_HOURS.get(to_stage)
                    if hours is not None:
                        await conn.execute(
                            "UPDATE leads SET funnel_stage = $1, "
                            "next_followup_at = now() + make_interval(hours => $2), "
                            "followup_sent_count = 0, updated_at = now() WHERE phone = $3",
                            to_stage, hours, phone,
                        )
                    else:
                        # активная стадия, для которой нет записи в FOLLOWUP_FIRST_DELAY_HOURS
                        await conn.execute(
                            "UPDATE leads SET funnel_stage = $1, updated_at = now() WHERE phone = $2",
                            to_stage, phone,
                        )

                await conn.execute(
                    "INSERT INTO funnel_events (lead_phone, from_stage, to_stage, meta) "
                    "VALUES ($1, $2, $3, $4)",
                    phone, current, to_stage, meta or {},
                )
        return True
    except Exception:
        logger.exception("set_funnel_stage failed: phone=%s to=%s", phone, to_stage)
        raise


# ===== Мини-CRM: список лидов с фильтрами/поиском/пагинацией (/api/mini/leads) =====

# Разрешённые режимы сортировки — защита от инъекции в ORDER BY (значение не может
# идти параметром, поэтому маппим ключ на заранее заданный безопасный SQL-фрагмент).
_LEADS_SORT_SQL: dict[str, str] = {
    # leads.last_message_at никто не пишет (NULL у всех, 2026-11-27) — свежесть по последнему сообщению
    # (m — LATERAL из _LEADS_SELECT), лид без переписки (заведён руками) — по дате создания
    "recent": "COALESCE(m.created_at, l.last_message_at, l.created_at) DESC NULLS LAST",
    # «ждут ответа»: дольше всех ждёт — сверху
    "waiting": "COALESCE(l.last_inbound_at, l.manual_until) ASC NULLS LAST",
    "stage": "l.funnel_stage ASC, COALESCE(m.created_at, l.last_message_at, l.created_at) DESC NULLS LAST",
    # «ждут одобрения Instagram»: дольше всех ждет — сверху
    "red": "l.extra_data->'red_pendiente'->>'at' ASC NULLS LAST",
}

# Прислал соцсеть вместо фото, бот ждет одобрения (то же условие, что red_pendientes_para_recordar)
RED_SQL = ("l.extra_data ? 'red_pendiente' AND l.photo_received IS NOT TRUE "
           "AND COALESCE(l.do_not_contact, false) = false")

# Базовый SELECT листинга (колонки + JOINs), без WHERE/ORDER/LIMIT — общий для
# страницы и экспорта (одинаковая выборка). LATERAL — последнее сообщение лида.
_LEADS_SELECT = (
    "SELECT l.phone, l.whatsapp_name, l.name, l.funnel_stage, l.mode, l.interest, "
    "l.age, l.profession, l.city, l.last_message_at, l.last_inbound_at, "
    "l.is_single, l.marital_status, l.manual_until, l.videocall_at, l.do_not_contact, "
    "l.extra_data->>'videocall_assignee' AS videocall_assignee, l.extra_data->'handoff' AS handoff, "
    "l.extra_data->'red_pendiente' AS red_pendiente, l.photo_received, "
    "l.extra_data->>'owner' AS owner, l.extra_data->>'contact_phone' AS contact_phone, l.source_campaign, "
    # EXISTS, а не LEFT JOIN: номер бывает в whitelist в двух формах (wa_52… и wa_521…) —
    # JOIN задваивал лида в выгрузке и поиске (1412 строк на 1320 лидов, 2026-11-27)
    f"EXISTS (SELECT 1 FROM bot_whitelist w WHERE {_WL_JOIN}) AS is_client, "
    "m.text AS last_message_text, m.sender AS last_message_sender, "
    "m.direction AS last_message_direction, m.created_at AS last_message_created_at "
    "FROM leads l "
    "LEFT JOIN LATERAL ("
    "  SELECT text, sender, direction, created_at FROM messages "
    "  WHERE lead_phone = l.phone ORDER BY created_at DESC LIMIT 1"
    ") m ON true "
)


# «Ждут ответа» (CRM, 2026-11-26): последнее сообщение от лида, он писал за последние 7 дней, ему можно писать
# (не do_not_contact и не заблокирован: block_lead ставит ручной режим на 100 лет). Бот отвечает за секунды, так
# что «последнее от лида» = никто не ответил: бот молчит (ручной режим, пауза, английский, просит звонок).
# Окно в 7 дней — иначе сюда попали бы сотни старых переписок Ани с телефона (ручной режим, 710 лидов).
# Должно совпадать с mini_api._lead_status.
WAITING_SQL = (
    "COALESCE(l.do_not_contact, false) = false "
    "AND (l.manual_until IS NULL OR l.manual_until < now() + interval '10 years') "
    "AND l.last_inbound_at > now() - interval '7 days' AND (SELECT mm.direction FROM messages mm "
    "WHERE mm.lead_phone = l.phone ORDER BY mm.created_at DESC LIMIT 1) = 'inbound'"
)


def _leads_where(stages, mode, interest, since, search, exclude_clients=False,
                 waiting=False, owner=None, red=False, extra: dict | None = None,
                 vista: str = "trabajo") -> tuple[str, list]:
    """Собрать WHERE + args для фильтра лидов (общее для листинга и экспорта).

    exclude_clients: не показывать whitelisted-номера (у них свой экран «Клиенты»,
    не нужно дублировать в списке лидов). По умолчанию False — экспорт CSV как был,
    со всеми (там есть отдельная колонка «Клиент»).

    Возвращает (where_sql, args). Инъекция-безопасно: значения идут параметрами,
    поиск экранирует LIKE-метасимволы (%, _, \\)."""
    where: list[str] = []
    args: list = []
    # vista (2026-11-29): «trabajo» — рабочие списки (без тестовых и архива WhatsApp), «archivo» — только архив
    # WhatsApp, «sin_test» — все, кроме тестовых (поиск по номеру находит и старых)
    where.append(sql_archivo() if vista == "archivo" else sql_no_test() if vista == "sin_test" else sql_trabajo())
    if waiting:
        where.append(WAITING_SQL)
    if red:
        where.append(RED_SQL)
    if owner:
        # «Мои»: кто ведёт (extra_data.owner), а если не назначен — кто ведёт созвон
        args.append(owner)
        where.append(f"COALESCE(l.extra_data->>'owner', l.extra_data->>'videocall_assignee') = ${len(args)}")
    if exclude_clients:
        where.append("NOT EXISTS (SELECT 1 FROM bot_whitelist bw "
                     f"WHERE {sql_canonical('bw.phone')} = {sql_canonical('l.phone')})")
    if stages:
        args.append(list(stages))
        where.append(f"l.funnel_stage = ANY(${len(args)}::text[])")
    if mode in ("auto", "manual"):
        args.append(mode)
        where.append(f"l.mode = ${len(args)}")
    if interest:
        args.append(interest)
        where.append(f"l.interest = ${len(args)}")
    if since:
        args.append(since)
        # last_message_at никто не пишет — активность по входящим/созданию (2026-11-27)
        where.append(f"GREATEST(l.last_inbound_at, l.last_message_at, l.created_at) >= ${len(args)}::timestamptz")
    if search and search.strip():
        esc = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        args.append(f"%{esc}%")
        p = len(args)
        # Номер целиком (≥10 цифр, любые пробелы/+/дефисы) — ищем по последним 10 цифрам:
        # так '5255…', '52 1 55…' и '55…' находят и 'wa_521…', и 'wa_52…'.
        digits = re.sub(r"\D", "", search)
        phone_clause = ""
        if len(digits) >= 10:
            args.append(f"%{digits[-10:]}")
            phone_clause = f" OR l.phone LIKE ${len(args)}"
            # лид из Telegram: ключ tg_<id>, номер — тот, что он дал (extra_data.contact_phone)
            args.append(digits[-10:])
            phone_clause += (f" OR right(regexp_replace(COALESCE(l.extra_data->>'contact_phone', ''), "
                             f"'[^0-9]', '', 'g'), 10) = ${len(args)}")
        where.append(
            f"(l.name ILIKE ${p} ESCAPE '\\' OR l.whatsapp_name ILIKE ${p} ESCAPE '\\' "
            f"OR l.phone ILIKE ${p} ESCAPE '\\'{phone_clause})"
        )
    # Фильтры CRM (документ Риты, 2026-11-28): источник, город, возраст, звонок скоро, просроченная задача
    ex = extra or {}
    if ex.get("source") == "none":
        where.append("COALESCE(l.source_campaign, '') = ''")
    elif ex.get("source"):
        args.append(ex["source"])
        where.append(f"l.source_campaign = ${len(args)}")
    if ex.get("city"):
        args.append(ex["city"].strip())
        where.append(f"lower(trim(l.city)) = lower(${len(args)})")
    if ex.get("age_min") is not None:
        args.append(int(ex["age_min"]))
        where.append(f"l.age >= ${len(args)}")
    if ex.get("age_max") is not None:
        args.append(int(ex["age_max"]))
        where.append(f"l.age <= ${len(args)}")
    if ex.get("call_soon"):
        where.append("l.videocall_at > now() AND l.videocall_at <= now() + interval '24 hours'")
    if ex.get("task_overdue"):
        where.append("EXISTS (SELECT 1 FROM lead_tasks t WHERE t.lead_phone = l.phone AND t.done_at IS NULL "
                     "AND t.due_at < now())")
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    return where_sql, args


async def lead_cities(limit: int = 30) -> list[str]:
    """Города лидов для фильтра CRM — самые частые сверху."""
    try:
        rows = await _get_pool().fetch(
            f"SELECT min(trim(city)) AS city FROM leads WHERE COALESCE(trim(city), '') <> '' AND {sql_trabajo('leads')} "
            "GROUP BY lower(trim(city)) ORDER BY count(*) DESC LIMIT $1", limit)
    except Exception:
        logger.exception("lead_cities failed")
        raise
    return [r["city"] for r in rows]


async def list_leads_page(
    *,
    stages: list[str] | None = None,
    mode: str | None = None,
    interest: str | None = None,
    since: str | None = None,
    search: str | None = None,
    sort: str = "recent",
    limit: int = 20,
    offset: int = 0,
    waiting: bool = False,
    owner: str | None = None,
    include_clients: bool = False,
    red: bool = False,
    extra: dict | None = None,
    vista: str = "trabajo",
) -> dict:
    """Страница лидов для мини-CRM. Возвращает {"leads": [...], "total": int, "waiting": int}.
    waiting=True — только «ждут ответа» (WAITING_SQL), дольше ждущие сверху; "waiting" в ответе — их число
    (без поиска и фильтров: для счётчика на вкладке).

    Фильтры (все опциональны, комбинируются через AND):
      - stages: список кодов funnel_stage (OR внутри списка)
      - mode: 'auto' | 'manual'
      - interest: 'event' | 'agency' | 'both'
      - since: ISO-дата/время — last_message_at >= since
      - search: подстрока по имени/whatsapp_name/телефону (ILIKE)
    sort: 'recent' (по last_message_at, свежие сверху — дефолт) | 'stage'.
    Каждый лид: превью последнего сообщения (LATERAL к messages) и is_client
    (есть ли в bot_whitelist). total — общее число под фильтром (для пагинации).

    Whitelisted-номера (клиенты) в этот список НЕ попадают — у них свой экран
    «Клиенты» (/api/mini/whitelist), не нужно дублировать.
    """
    # include_clients — глобальный поиск и «+ Гость»: клиента агентства тоже надо найти (2026-11-27)
    # поиск по имени или номеру в рабочих списках находит и старых из WhatsApp (не тестовых) — 2026-11-29
    if vista == "trabajo" and search and search.strip():
        vista = "sin_test"
    where_sql, args = _leads_where(stages, mode, interest, since, search, exclude_clients=not include_clients,
                                   waiting=waiting, owner=owner, red=red, extra=extra, vista=vista)
    order_sql = (_LEADS_SORT_SQL["waiting"] if waiting else _LEADS_SORT_SQL["red"] if red
                 else _LEADS_SORT_SQL.get(sort, _LEADS_SORT_SQL["recent"]))
    waiting_where, _ = _leads_where(None, None, None, None, None, exclude_clients=True, waiting=True)

    limit = max(1, min(int(limit), 500))  # жёсткий потолок страницы (таблица CRM — до 500)
    offset = max(0, int(offset))
    data_args = args + [limit, offset]
    data_sql = _LEADS_SELECT + (
        f"{where_sql} ORDER BY {order_sql} LIMIT ${len(args)+1} OFFSET ${len(args)+2}"
    )
    count_sql = f"SELECT count(*) FROM leads l {where_sql}"

    try:
        pool = _get_pool()
        rows = await pool.fetch(data_sql, *data_args)
        total = await pool.fetchval(count_sql, *args) if args else await pool.fetchval(count_sql)
        n_waiting = await pool.fetchval(f"SELECT count(*) FROM leads l {waiting_where}")
    except Exception:
        logger.exception(
            "list_leads_page failed: stages=%s mode=%s interest=%s search=%r sort=%s",
            stages, mode, interest, search, sort,
        )
        raise
    return {"leads": [dict(r) for r in rows], "total": int(total or 0), "waiting": int(n_waiting or 0)}


async def list_upcoming_calls(since, limit: int = 50) -> list[dict]:
    """Записанные созвоны с момента since (CRM «Созвоны», 2026-11-26), ближайшие сверху."""
    try:
        rows = await _get_pool().fetch(
            "SELECT phone, name, whatsapp_name, age, profession, city, funnel_stage, videocall_at, "
            "extra_data->>'videocall_assignee' AS videocall_assignee, interest, photo_received, "
            "extra_data->'call_confirm' AS call_confirm "
            f"FROM leads WHERE videocall_at >= $1 AND {sql_no_test('leads')} ORDER BY videocall_at ASC LIMIT $2",
            since, limit)
    except Exception:
        logger.exception("list_upcoming_calls failed")
        raise
    return [dict(r) for r in rows]


async def list_leads_for_export(
    *,
    stages: list[str] | None = None,
    mode: str | None = None,
    interest: str | None = None,
    since: str | None = None,
    search: str | None = None,
    sort: str = "recent",
    limit: int = 10000,
    waiting: bool = False,
    owner: str | None = None,
    extra: dict | None = None,
    vista: str = "trabajo",
) -> list[dict]:
    """Все лиды под фильтром (без пагинации) для CSV-экспорта. Те же фильтры/колонки,
    что и list_leads_page. Жёсткий потолок limit — защита от гигантской выгрузки.
    waiting=True — только «ждут ответа» (как вкладка в CRM)."""
    where_sql, args = _leads_where(stages, mode, interest, since, search, waiting=waiting, owner=owner, extra=extra,
                                   vista=vista)
    order_sql = _LEADS_SORT_SQL.get(sort, _LEADS_SORT_SQL["recent"])
    limit = max(1, min(int(limit), 20000))
    sql = _LEADS_SELECT + f"{where_sql} ORDER BY {order_sql} LIMIT ${len(args)+1}"
    try:
        rows = await _get_pool().fetch(sql, *(args + [limit]))
    except Exception:
        logger.exception("list_leads_for_export failed: search=%r", search)
        raise
    return [dict(r) for r in rows]


# ===== Мини-CRM: статистика (/api/mini/stats) — переиспользуем вьюхи БД =====

async def get_funnel_stats() -> list[dict]:
    """Воронка по стадиям из вьюхи v_funnel_stats (агрегаты считает БД).
    Возвращает строки только по непустым стадиям: funnel_stage, total, last_24h, last_7d."""
    try:
        rows = await _get_pool().fetch(
            "SELECT funnel_stage, total, last_24h, last_7d FROM v_funnel_stats"
        )
    except Exception:
        logger.exception("get_funnel_stats failed")
        raise
    return [dict(r) for r in rows]


async def get_lead_counts() -> dict:
    """Счётчики лидов одним запросом: всего / новых сегодня / новых за 7 дней."""
    try:
        row = await _get_pool().fetchrow(
            "SELECT count(*) AS total, "
            "count(*) FILTER (WHERE created_at >= date_trunc('day', now())) AS today, "
            "count(*) FILTER (WHERE created_at >= now() - interval '7 days') AS week "
            f"FROM leads WHERE {sql_trabajo('leads')}"
        )
    except Exception:
        logger.exception("get_lead_counts failed")
        raise
    return dict(row)


async def get_pending_escalations(limit: int = 50) -> list[dict]:
    """Зависшие эскалации (ждут ответа менеджера) из v_pending_escalations,
    самые срочные сверху (minutes_left по возрастанию)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT phone, whatsapp_name, escalate_reason, minutes_left, last_inbound_at "
            "FROM v_pending_escalations ORDER BY minutes_left ASC NULLS LAST LIMIT $1",
            limit,
        )
    except Exception:
        logger.exception("get_pending_escalations failed")
        raise
    return [dict(r) for r in rows]


async def count_pending_escalations() -> int:
    """Число зависших эскалаций (для счётчика на дашборде)."""
    try:
        n = await _get_pool().fetchval("SELECT count(*) FROM v_pending_escalations")
    except Exception:
        logger.exception("count_pending_escalations failed")
        raise
    return int(n or 0)


# ===== Мини-CRM: экран «Клиенты» (whitelist) (/api/mini/whitelist) =====

# «Клиенты» делятся на клиентов агентства и личные контакты Ани (reason='personal_contact': 4555
# номеров из её телефона, бот им молчит — 2026-11-27 разведены по вкладкам)
_WL_KIND_SQL = {"clients": "w.reason IS DISTINCT FROM 'personal_contact'",
                "contacts": "w.reason = 'personal_contact'"}


def _whitelist_search_where(search: str | None, kind: str | None = None) -> tuple[str, list]:
    """WHERE для поиска в «Клиентах»: имя/note (ILIKE) ИЛИ номер (≥4 цифр — по хвосту
    до 10 цифр, так 'wa_52…' и 'wa_521…' находятся одним запросом). kind — clients|contacts|None."""
    where, args = _whitelist_text_where(search)
    kind_sql = _WL_KIND_SQL.get(kind or "")
    if kind_sql:
        where = f"{where} AND {kind_sql}" if where else f"WHERE {kind_sql}"
    return where, args


def _whitelist_text_where(search: str | None) -> tuple[str, list]:
    s = (search or "").strip()
    if not s:
        return "", []
    esc = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    args: list = [f"%{esc}%"]
    clause = ("(l.name ILIKE $1 ESCAPE '\\' OR l.whatsapp_name ILIKE $1 ESCAPE '\\' "
              "OR w.note ILIKE $1 ESCAPE '\\'")
    digits = re.sub(r"\D", "", s)
    if len(digits) >= 4:
        args.append(f"%{digits[-10:]}%")
        clause += " OR w.phone LIKE $2"
    return "WHERE " + clause + ")", args


async def list_whitelist_with_names(limit: int = 500, search: str | None = None,
                                    kind: str | None = None) -> list[dict]:
    """Whitelist для экрана «Клиенты»: имя лида (если он есть в leads) + причина/
    кто добавил/дата. Новые сверху. Связь с leads — по канону номера (wa_52…/wa_521…).
    search — серверный поиск по имени/номеру (в таблице тысячи записей)."""
    where, args = _whitelist_search_where(search, kind)
    try:
        rows = await _get_pool().fetch(
            "SELECT w.phone, w.reason, w.added_by, w.added_at, l.name, l.whatsapp_name, l.phone AS lead_phone "
            f"FROM bot_whitelist w LEFT JOIN leads l ON {_WL_JOIN} {where} "
            f"ORDER BY w.added_at DESC LIMIT ${len(args) + 1}",
            *args, limit,
        )
    except Exception:
        logger.exception("list_whitelist_with_names failed")
        raise
    return [dict(r) for r in rows]


async def count_whitelist(search: str | None = None, kind: str | None = None) -> int:
    """Сколько записей в «Клиентах» (под поиском или всего) — для счётчика в CRM."""
    where, args = _whitelist_search_where(search, kind)
    try:
        return int(await _get_pool().fetchval(
            f"SELECT count(*) FROM bot_whitelist w LEFT JOIN leads l ON {_WL_JOIN} {where}",
            *args))
    except Exception:
        logger.exception("count_whitelist failed")
        raise


# ===== Мини-CRM: карточка лида — таймлайн, заметки, действия (/api/mini/lead/*) =====

async def get_funnel_events(phone: str) -> list[dict]:
    """Смены стадий лида для таймлайна (старые → новые). ВНИМАНИЕ: столбец времени
    в funnel_events — changed_at (не created_at)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT id, from_stage, to_stage, meta, changed_at FROM funnel_events "
            "WHERE lead_phone = $1 ORDER BY changed_at ASC",
            phone,
        )
    except Exception:
        logger.exception("get_funnel_events failed: phone=%s", phone)
        raise
    return [dict(r) for r in rows]


async def get_manager_actions(phone: str) -> list[dict]:
    """Действия менеджера по лиду для таймлайна (старые → новые)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT id, action, performed_by, meta, created_at FROM manager_actions "
            "WHERE lead_phone = $1 ORDER BY created_at ASC",
            phone,
        )
    except Exception:
        logger.exception("get_manager_actions failed: phone=%s", phone)
        raise
    return [dict(r) for r in rows]


async def log_manager_action(phone: str, action: str, performed_by: str,
                             meta: dict | None = None) -> None:
    """Записать действие менеджера в manager_actions (для таймлайна и аудита).

    Вызывается из мини-аппа при takeover/release/stop/resume/whitelist — иначе
    системных строк «Взято в работу» и т.п. в истории неоткуда взять (сами
    set_manual/set_auto только меняют mode, ничего не логируя)."""
    try:
        await _get_pool().execute(
            "INSERT INTO manager_actions (lead_phone, action, performed_by, meta) "
            "VALUES ($1, $2, $3, $4)",
            phone, action, performed_by, meta or {},
        )
    except Exception:
        logger.exception("log_manager_action failed: phone=%s action=%s", phone, action)
        raise


async def get_lead_notes(phone: str) -> list[dict]:
    """Внутренние заметки лида (старые → новые)."""
    try:
        rows = await _get_pool().fetch(
            "SELECT id, text, created_at FROM lead_notes "
            "WHERE lead_phone = $1 ORDER BY created_at ASC",
            phone,
        )
    except Exception:
        logger.exception("get_lead_notes failed: phone=%s", phone)
        raise
    return [dict(r) for r in rows]


async def add_lead_note(phone: str, text: str) -> dict:
    """Добавить заметку. Вернуть созданную строку (id, text, created_at)."""
    try:
        row = await _get_pool().fetchrow(
            "INSERT INTO lead_notes (lead_phone, text) VALUES ($1, $2) "
            "RETURNING id, text, created_at",
            phone, text,
        )
    except Exception:
        logger.exception("add_lead_note failed: phone=%s", phone)
        raise
    return dict(row)


async def save_manual_message(phone: str, text: str, delivered: bool, by: str | None = None) -> dict:
    """Сохранить РУЧНОЕ исходящее сообщение (менеджер из мини-CRM).

    sender='anna' + meta.manual=true → в таймлайне подпишется «Anna» (как ручные
    ответы после takeover). meta.status = 'sent'|'failed' — доставлено ли в Wazzup,
    чтобы неудачная отправка была видна в истории, а не терялась молча.
    Возвращает созданную строку (id, text, created_at, meta)."""
    meta = {"manual": True, "status": "sent" if delivered else "failed"}
    if by:
        meta["by"] = by      # кто из команды написал (Арина / Аня / Рита) — подпись в CRM
    try:
        row = await _get_pool().fetchrow(
            "INSERT INTO messages (lead_phone, direction, sender, text, processed, "
            "processed_at, meta) VALUES ($1, 'outbound', 'anna', $2, true, now(), $3) "
            "RETURNING id, text, created_at, meta",
            phone, text, meta,
        )
    except Exception:
        logger.exception("save_manual_message failed: phone=%s", phone)
        raise
    return dict(row)


async def get_whitelist_entry(phone: str) -> dict | None:
    """Запись whitelist по телефону (reason/added_by/added_at) или None. Телефон
    канонизируется; ищем по всем формам номера (wa_52…/wa_521…), точная — приоритетнее."""
    key = canonical_phone(phone)
    if not key:
        raise ValueError(f"Невозможно нормализовать телефон: {phone!r}")
    try:
        row = await _get_pool().fetchrow(
            "SELECT phone, reason, added_by, added_at FROM bot_whitelist "
            "WHERE phone = ANY($1::text[]) ORDER BY (phone = $2) DESC LIMIT 1",
            phone_variants(key), _wa_phone(phone),
        )
    except Exception:
        logger.exception("get_whitelist_entry failed: phone=%s", key)
        raise
    return dict(row) if row else None


async def resume_lead(phone: str) -> bool:
    """Контр-действие к block_lead (кнопка «Вернуть боту»): снять do_not_contact,
    вернуть в auto. Атомарный условный UPDATE (без read-then-write) — безопасно при
    нескольких менеджерах на одном лиде. Возврат — найден ли лид."""
    try:
        row = await _get_pool().fetchrow(
            "UPDATE leads SET do_not_contact = false, mode = 'auto', "
            "manual_until = NULL, updated_at = now(), "
            "extra_data = COALESCE(extra_data, '{}'::jsonb) - 'red_pendiente' WHERE phone = $1 RETURNING phone",
            phone,
        )
    except Exception:
        logger.exception("resume_lead failed: phone=%s", phone)
        raise
    found = row is not None
    logger.info("resume: %s → auto, do_not_contact=false (найден=%s)", phone, found)
    return found


# ===== CRM: созвоны (запись → расшифровка → разбор, итог) и задачи — миграция 009 =====
# Аудио не храним (решение владелицы): в lead_calls только текст расшифровки и разбор.

# Колонки lead_calls без расшифровки: в списках её не отдаём (на 45 минут — десятки КБ).
_CALL_COLS = ("id, lead_phone, call_at, status, duration_sec, summary, error, outcome, "
              "outcome_reason, amount, currency, created_by, created_at, updated_at, "
              # есть ли расшифровка (сам текст не тянем): разбор упал — текст всё равно можно открыть (2026-11-27)
              "(transcript IS NOT NULL AND transcript <> '') AS has_transcript")
# Что можно менять через update_lead_call. Имена колонок — только отсюда (защита от инъекции).
CALL_UPDATE_COLUMNS: frozenset[str] = frozenset({
    "call_at", "status", "duration_sec", "transcript", "summary", "error",
    "outcome", "outcome_reason", "amount", "currency",
})


async def create_lead_call(phone: str, call_at: datetime, *, status: str = "none",
                           created_by: str | None = None, outcome: str | None = None,
                           outcome_reason: str | None = None, amount=None,
                           currency: str | None = None) -> dict:
    """Новая строка созвона. Вернуть её (без расшифровки)."""
    try:
        row = await _get_pool().fetchrow(
            "INSERT INTO lead_calls (lead_phone, call_at, status, created_by, outcome, "
            "outcome_reason, amount, currency) VALUES ($1, $2, $3, $4, $5, $6, $7, $8) "
            f"RETURNING {_CALL_COLS}",
            phone, call_at, status, created_by, outcome, outcome_reason, amount, currency)
    except Exception:
        logger.exception("create_lead_call failed: phone=%s", phone)
        raise
    return dict(row)


async def update_lead_call(call_id: int, **fields) -> dict | None:
    """Обновить переданные поля созвона (+ updated_at). Вернуть строку (без расшифровки) или None."""
    unknown = set(fields) - CALL_UPDATE_COLUMNS
    if unknown:
        raise ValueError(f"Недопустимые колонки lead_calls: {sorted(unknown)}")
    if not fields:
        return await get_lead_call(call_id, with_transcript=False)
    cols = list(fields)
    set_clause = ", ".join(f"{c} = ${i}" for i, c in enumerate(cols, start=1))
    sql = (f"UPDATE lead_calls SET {set_clause}, updated_at = now() "
           f"WHERE id = ${len(cols) + 1} RETURNING {_CALL_COLS}")
    try:
        row = await _get_pool().fetchrow(sql, *[fields[c] for c in cols], call_id)
    except Exception:
        logger.exception("update_lead_call failed: id=%s fields=%s", call_id, cols)
        raise
    return dict(row) if row else None


async def get_lead_call(call_id: int, with_transcript: bool = True) -> dict | None:
    """Созвон по id (по умолчанию — с расшифровкой) или None."""
    cols = _CALL_COLS + (", transcript" if with_transcript else "")
    try:
        row = await _get_pool().fetchrow(f"SELECT {cols} FROM lead_calls WHERE id = $1", call_id)
    except Exception:
        logger.exception("get_lead_call failed: id=%s", call_id)
        raise
    return dict(row) if row else None


async def list_lead_calls(phone: str) -> list[dict]:
    """Созвоны лида, новые сверху (без расшифровки)."""
    try:
        rows = await _get_pool().fetch(
            f"SELECT {_CALL_COLS} FROM lead_calls WHERE lead_phone = $1 "
            "ORDER BY call_at DESC, id DESC", phone)
    except Exception:
        logger.exception("list_lead_calls failed: phone=%s", phone)
        raise
    return [dict(r) for r in rows]


async def find_call_near(phone: str, at: datetime, hours: int = 3,
                         statuses: tuple[str, ...] | None = None) -> dict | None:
    """Ближайший по времени созвон лида в окне ±hours от at (по желанию — только с такими status).
    Нужен, чтобы итог и запись одного и того же созвона легли в одну строку, а не в две."""
    sql = (f"SELECT {_CALL_COLS} FROM lead_calls WHERE lead_phone = $1 "
           "AND call_at BETWEEN $2::timestamptz - make_interval(hours => $3::int) "
           "AND $2::timestamptz + make_interval(hours => $3::int)")
    args: list = [phone, at, hours]
    if statuses:
        sql += " AND status = ANY($4::text[])"
        args.append(list(statuses))
    sql += " ORDER BY abs(extract(epoch FROM call_at - $2::timestamptz)), id DESC LIMIT 1"
    try:
        row = await _get_pool().fetchrow(sql, *args)
    except Exception:
        logger.exception("find_call_near failed: phone=%s", phone)
        raise
    return dict(row) if row else None


async def has_call_outcome_near(phone: str, at: datetime, hours: int = 3) -> bool:
    """Отмечен ли итог созвона, который был около at (±hours)."""
    try:
        v = await _get_pool().fetchval(
            "SELECT EXISTS (SELECT 1 FROM lead_calls WHERE lead_phone = $1 AND outcome IS NOT NULL "
            "AND call_at BETWEEN $2::timestamptz - make_interval(hours => $3::int) "
            "AND $2::timestamptz + make_interval(hours => $3::int))",
            phone, at, hours)
    except Exception:
        logger.exception("has_call_outcome_near failed: phone=%s", phone)
        raise
    return bool(v)


async def list_calls_awaiting_outcome(now: datetime, days: int = 14, hours: int = 3,
                                      limit: int = 50) -> list[dict]:
    """Прошедшие созвоны (videocall_at за последние days дней) без отмеченного итога.
    Итог «отмечен» — есть строка lead_calls с outcome и call_at в окне ±hours от videocall_at.
    call_id / recording_status — ближайшая строка lead_calls в этом окне (запись), если есть."""
    try:
        rows = await _get_pool().fetch(
            "SELECT l.phone, l.name, l.whatsapp_name, l.age, l.profession, l.city, l.funnel_stage, "
            "l.videocall_at, l.extra_data->>'videocall_assignee' AS videocall_assignee, l.interest, "
            "l.photo_received, c.id AS call_id, c.status AS recording_status "
            "FROM leads l LEFT JOIN LATERAL ("
            "  SELECT id, status FROM lead_calls lc WHERE lc.lead_phone = l.phone "
            "  AND lc.call_at BETWEEN l.videocall_at - make_interval(hours => $3::int) "
            "  AND l.videocall_at + make_interval(hours => $3::int) "
            "  ORDER BY abs(extract(epoch FROM lc.call_at - l.videocall_at)), lc.id DESC LIMIT 1"
            ") c ON true "
            "WHERE l.videocall_at < $1::timestamptz "
            f"AND l.videocall_at >= $1::timestamptz - make_interval(days => $2::int) AND {sql_no_test('l')} "
            "AND NOT EXISTS (SELECT 1 FROM lead_calls o WHERE o.lead_phone = l.phone "
            "  AND o.outcome IS NOT NULL "
            "  AND o.call_at BETWEEN l.videocall_at - make_interval(hours => $3::int) "
            "  AND l.videocall_at + make_interval(hours => $3::int)) "
            "ORDER BY l.videocall_at DESC LIMIT $4",
            now, days, hours, limit)
    except Exception:
        logger.exception("list_calls_awaiting_outcome failed")
        raise
    return [dict(r) for r in rows]


async def fail_orphaned_calls(error: str) -> int:
    """На старте: записи «в обработке» осиротели (процесс перезапустился посреди разбора) →
    failed с понятной причиной, чтобы не висели вечно. Вернуть, сколько таких было."""
    try:
        rows = await _get_pool().fetch(
            "UPDATE lead_calls SET status = 'failed', error = $1, updated_at = now() "
            "WHERE status = 'processing' RETURNING id", error)
    except Exception:
        logger.exception("fail_orphaned_calls failed")
        raise
    return len(rows)


async def set_lead_owner(phone: str, owner: str | None) -> bool:
    """Ответственный за лида → extra_data.owner (без новой колонки). None — снять.
    Вернуть, найден ли лид."""
    if owner is None:
        sql = ("UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) - 'owner', "
               "updated_at = now() WHERE phone = $1 RETURNING phone")
        args: tuple = (phone,)
    else:
        sql = ("UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
               "|| jsonb_build_object('owner', $2::text), updated_at = now() "
               "WHERE phone = $1 RETURNING phone")
        args = (phone, owner)
    try:
        row = await _get_pool().fetchrow(sql, *args)
    except Exception:
        logger.exception("set_lead_owner failed: phone=%s", phone)
        raise
    return row is not None


# Задача + имя лида (для списка задач). Используется в CTE после INSERT/UPDATE.
_TASK_SELECT = ("SELECT t.id, t.lead_phone, t.title, t.due_at, t.assignee, t.done_at, t.source, "
                "t.created_by, t.created_at, COALESCE(l.name, l.whatsapp_name) AS lead_name ")


async def create_lead_task(phone: str, title: str, *, due_at: datetime | None = None,
                           assignee: str | None = None, source: str | None = None,
                           created_by: str | None = None) -> dict:
    """Новая задача по лиду. Вернуть её с именем лида."""
    try:
        row = await _get_pool().fetchrow(
            "WITH t AS (INSERT INTO lead_tasks (lead_phone, title, due_at, assignee, source, created_by) "
            "VALUES ($1, $2, $3, $4, $5, $6) RETURNING *) "
            + _TASK_SELECT + "FROM t LEFT JOIN leads l ON l.phone = t.lead_phone",
            phone, title, due_at, assignee, source, created_by)
    except Exception:
        logger.exception("create_lead_task failed: phone=%s", phone)
        raise
    return dict(row)


async def complete_task(task_id: int) -> dict | None:
    """Отметить задачу сделанной (повторно — время не сдвигаем). None — задачи нет."""
    try:
        row = await _get_pool().fetchrow(
            "WITH t AS (UPDATE lead_tasks SET done_at = COALESCE(done_at, now()) WHERE id = $1 "
            "RETURNING *) " + _TASK_SELECT + "FROM t LEFT JOIN leads l ON l.phone = t.lead_phone",
            task_id)
    except Exception:
        logger.exception("complete_task failed: id=%s", task_id)
        raise
    return dict(row) if row else None


async def update_task(task_id: int, *, title: str | None = None, due_at: datetime | None = None) -> dict | None:
    """Поменять текст и/или срок задачи (кнопки после созвона в Telegram, 2026-12-02). None — задачи нет."""
    try:
        row = await _get_pool().fetchrow(
            "WITH t AS (UPDATE lead_tasks SET title = COALESCE($2, title), due_at = COALESCE($3, due_at) "
            "WHERE id = $1 RETURNING *) " + _TASK_SELECT + "FROM t LEFT JOIN leads l ON l.phone = t.lead_phone",
            task_id, title, due_at)
    except Exception:
        logger.exception("update_task failed: id=%s", task_id)
        raise
    return dict(row) if row else None


async def delete_task(task_id: int) -> bool:
    """Удалить задачу. Вернуть, была ли она."""
    try:
        row = await _get_pool().fetchrow("DELETE FROM lead_tasks WHERE id = $1 RETURNING id", task_id)
    except Exception:
        logger.exception("delete_task failed: id=%s", task_id)
        raise
    return row is not None


# Вид списка задач → условие и сортировка. {start}/{end} — начало и конец сегодняшнего дня
# по Мехико (подставляются параметрами). Задачи без срока — в «upcoming» (в конце), чтобы не терялись.
_TASK_VIEWS: dict[str, tuple[str, str]] = {
    "today": ("t.done_at IS NULL AND t.due_at >= {start} AND t.due_at < {end}", "t.due_at ASC, t.id ASC"),
    "overdue": ("t.done_at IS NULL AND t.due_at < {start}", "t.due_at ASC, t.id ASC"),
    "upcoming": ("t.done_at IS NULL AND (t.due_at >= {end} OR t.due_at IS NULL)",
                 "t.due_at ASC NULLS LAST, t.created_at ASC"),
    "done": ("t.done_at IS NOT NULL", "t.done_at DESC, t.id DESC"),
}
TASK_VIEWS: tuple[str, ...] = tuple(_TASK_VIEWS)


async def list_tasks(view: str, day_start: datetime, day_end: datetime,
                     assignee: str | None = None, limit: int = 200) -> list[dict]:
    """Задачи по виду (today/overdue/upcoming/done), по желанию — только этого исполнителя."""
    if view not in _TASK_VIEWS:
        raise ValueError(f"Неизвестный вид задач: {view!r}")
    where_tmpl, order = _TASK_VIEWS[view]
    # В запрос — только те параметры, что есть в условии (лишний $n Postgres не примет).
    args: list = []
    subs: dict[str, str] = {}
    for key, value in (("start", day_start), ("end", day_end)):
        if "{" + key + "}" in where_tmpl:
            args.append(value)
            subs[key] = f"${len(args)}::timestamptz"
    where = where_tmpl.format(**subs)
    if assignee:
        args.append(assignee)
        where += f" AND t.assignee = ${len(args)}"
    args.append(limit)
    sql = (_TASK_SELECT + "FROM lead_tasks t LEFT JOIN leads l ON l.phone = t.lead_phone "
           f"WHERE ({where}) AND {sql_no_test('l')} ORDER BY {order} LIMIT ${len(args)}")
    try:
        rows = await _get_pool().fetch(sql, *args)
    except Exception:
        logger.exception("list_tasks failed: view=%s", view)
        raise
    return [dict(r) for r in rows]


async def list_lead_tasks(phone: str) -> list[dict]:
    """Все задачи лида (и сделанные) — для таймлайна карточки, старые → новые."""
    try:
        rows = await _get_pool().fetch(
            _TASK_SELECT + "FROM lead_tasks t LEFT JOIN leads l ON l.phone = t.lead_phone "
            "WHERE t.lead_phone = $1 ORDER BY t.created_at ASC, t.id ASC", phone)
    except Exception:
        logger.exception("list_lead_tasks failed: phone=%s", phone)
        raise
    return [dict(r) for r in rows]


async def count_open_tasks(phone: str) -> int:
    """Сколько несделанных задач у лида (бейдж в карточке)."""
    try:
        v = await _get_pool().fetchval(
            "SELECT count(*) FROM lead_tasks WHERE lead_phone = $1 AND done_at IS NULL", phone)
    except Exception:
        logger.exception("count_open_tasks failed: phone=%s", phone)
        raise
    return int(v or 0)


# ===== CRM 2026-11-27: новый лид руками, гости ивента, прошедшие созвоны =====

async def find_lead_by_any_phone(phone_key: str) -> dict | None:
    """Есть ли уже лид с этим номером: по ключу (любая форма wa_52/wa_521) или лид из Telegram,
    который дал этот номер (extra_data.contact_phone). Для «+ Лид» — чтобы не завести дубль."""
    variants = phone_variants(phone_key)
    if not variants:
        return None
    # лид из Telegram дал номер в любом виде («55 1234 5678», «+52 1 55…») — сравниваем последние 10 цифр
    last10 = re.sub(r"\D", "", variants[0])[-10:]
    try:
        row = await _get_pool().fetchrow(
            "SELECT * FROM leads WHERE phone = ANY($1::text[]) "
            "OR (phone LIKE 'tg\\_%' AND length($2) = 10 AND "
            "right(regexp_replace(COALESCE(extra_data->>'contact_phone', ''), '[^0-9]', '', 'g'), 10) = $2) "
            "ORDER BY (phone = ANY($1::text[])) DESC LIMIT 1", variants, last10)
    except Exception:
        logger.exception("find_lead_by_any_phone failed: phone=%s", phone_key)
        raise
    return dict(row) if row else None


async def create_manual_lead(phone_key: str, *, name: str | None, interest: str | None,
                             came_from: str | None, added_by: str | None,
                             tg_username: str | None = None) -> dict | None:
    """Лид, которого команда завела сама (не написал боту). Ручной режим: его ведёт человек,
    бот сам не вступает. None — такой ключ уже есть (гонка двух кликов)."""
    extra = {"added_by": added_by, "came_from": came_from,
             "added_at": datetime.now(timezone.utc).isoformat()}
    if tg_username:
        extra["tg_username"] = tg_username
    try:
        row = await _get_pool().fetchrow(
            "INSERT INTO leads (phone, name, interest, source, mode, manual_until, funnel_stage, extra_data, "
            "last_message_at) VALUES ($1, $2, $3, 'crm', 'manual', NULL, 'new', $4::jsonb, now()) "
            "ON CONFLICT (phone) DO NOTHING RETURNING *",
            phone_key, name, interest, {k: v for k, v in extra.items() if v})
    except Exception:
        logger.exception("create_manual_lead failed: phone=%s", phone_key)
        raise
    return dict(row) if row else None


async def set_event_guest(phone: str, event_date: str, guest: dict | None) -> bool:
    """Гость ивента → extra_data.event_guests[<дата ивента>] = {status, by, at, note}. None — убрать
    из списка. Ключ по дате: у каждого ивента свой список, история прошлых остаётся. Вернуть, найден ли лид."""
    if guest is None:
        sql = ("UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) "
               "#- ARRAY['event_guests', $2::text], updated_at = now() WHERE phone = $1 RETURNING phone")
        args: tuple = (phone, event_date)
    else:
        sql = ("UPDATE leads SET extra_data = jsonb_set(COALESCE(extra_data, '{}'::jsonb) || "
               "jsonb_build_object('event_guests', COALESCE(extra_data->'event_guests', '{}'::jsonb)), "
               "ARRAY['event_guests', $2::text], "
               # слить со старым: смена статуса без note не стирает заметку
               "COALESCE(extra_data->'event_guests'->$2::text, '{}'::jsonb) || $3::jsonb), "
               "updated_at = now() WHERE phone = $1 RETURNING phone")
        args = (phone, event_date, guest)
    try:
        row = await _get_pool().fetchrow(sql, *args)
    except Exception:
        logger.exception("set_event_guest failed: phone=%s date=%s", phone, event_date)
        raise
    return row is not None


async def list_event_guests(event_date: str) -> list[dict]:
    """Все гости ивента этой даты (любой статус) с анкетой; свежие изменения сверху."""
    try:
        rows = await _get_pool().fetch(
            "SELECT l.phone, l.name, l.whatsapp_name, l.age, l.profession, l.city, l.funnel_stage, "
            "l.photo_received, l.extra_data->>'tg_username' AS tg_username, "
            "l.extra_data->>'contact_phone' AS contact_phone, "
            "l.extra_data->'event_guests'->$1::text AS guest "
            f"FROM leads l WHERE l.extra_data->'event_guests' ? $1::text AND {sql_no_test('l')} "
            "ORDER BY l.extra_data->'event_guests'->$1::text->>'at' DESC NULLS LAST LIMIT 500", event_date)
    except Exception:
        logger.exception("list_event_guests failed: date=%s", event_date)
        raise
    return [dict(r) for r in rows]


async def list_past_calls(now: datetime, *, limit: int = 100, offset: int = 0,
                          hours: int = 3) -> tuple[list[dict], bool]:
    """Прошедшие созвоны для вкладки «Прошедшие»: строки lead_calls (запись и/или итог) +
    записанные созвоны лидов (leads.videocall_at в прошлом), у которых строки lead_calls рядом нет.
    Свежие сверху. Вернуть (строки, есть ли ещё)."""
    sql = (
        "SELECT * FROM ("
        "  SELECT c.id AS call_id, c.call_at AS at, c.status AS recording_status, c.outcome, "
        "         c.outcome_reason, c.amount, c.duration_sec, c.created_by, "
        "         l.phone, l.name, l.whatsapp_name, l.age, l.profession, l.city, l.funnel_stage, "
        "         l.extra_data->>'videocall_assignee' AS videocall_assignee, l.interest, l.photo_received "
        f"  FROM lead_calls c JOIN leads l ON l.phone = c.lead_phone WHERE c.call_at < $1 AND {sql_no_test('l')} "
        "  UNION ALL "
        "  SELECT NULL, l.videocall_at, NULL, NULL, NULL, NULL, NULL, NULL, "
        "         l.phone, l.name, l.whatsapp_name, l.age, l.profession, l.city, l.funnel_stage, "
        "         l.extra_data->>'videocall_assignee', l.interest, l.photo_received "
        f"  FROM leads l WHERE l.videocall_at < $1 AND {sql_no_test('l')} AND NOT EXISTS ("
        "    SELECT 1 FROM lead_calls o WHERE o.lead_phone = l.phone "
        "    AND o.call_at BETWEEN l.videocall_at - make_interval(hours => $4::int) "
        "    AND l.videocall_at + make_interval(hours => $4::int))"
        ") x ORDER BY at DESC, call_id DESC NULLS LAST LIMIT $2 OFFSET $3"
    )
    try:
        rows = await _get_pool().fetch(sql, now, limit + 1, offset, hours)
    except Exception:
        logger.exception("list_past_calls failed")
        raise
    rows = [dict(r) for r in rows]
    return rows[:limit], len(rows) > limit


# ===== Сделки (план Риты, 2026-11-27; migrations/010_crm_deals.sql) =====
# Таблица deals: одна строка — одна продажа человеку в одной воронке (event — билет на ивент,
# agency — подбор). У лида может быть несколько сделок. amount — сумма договора/билета,
# paid_amount — сколько реально оплачено (отчёт считает деньги по нему).

# paid_amount сюда не входит: «оплачено» = сумма строк deal_payments (_sync_paid), прямой записи нет (2026-11-28)
DEAL_COLUMNS = frozenset({"product", "amount", "currency", "status", "paid_at", "lost_reason",
                          "owner", "event_date", "closed_at", "stage_changed_at", "notes", "payment_method",
                          "created_by"})
DEAL_OPEN = ("open", "proposal", "contract", "deferred")

_DEAL_SELECT = (
    "SELECT d.id, d.lead_phone, d.product, d.amount, d.currency, d.status, d.paid_amount, d.paid_at, "
    "d.lost_reason, d.owner, d.event_date, d.closed_at, d.stage_changed_at, d.notes, d.created_by, "
    "d.created_at, d.updated_at, l.name AS lead_name, l.whatsapp_name AS lead_whatsapp_name, "
    "l.age AS lead_age, l.profession AS lead_profession, l.city AS lead_city "
    "FROM deals d LEFT JOIN leads l ON l.phone = d.lead_phone "
)


async def list_lead_deals(phone: str) -> list[dict]:
    """Все сделки лида: открытые сверху, потом свежие."""
    try:
        rows = await _get_pool().fetch(
            _DEAL_SELECT + "WHERE d.lead_phone = $1 "
            "ORDER BY (d.status = ANY($2::text[])) DESC, d.created_at DESC", phone, list(DEAL_OPEN))
    except Exception:
        logger.exception("list_lead_deals failed: phone=%s", phone)
        raise
    return [dict(r) for r in rows]


async def get_deal(deal_id: str) -> dict | None:
    try:
        row = await _get_pool().fetchrow(_DEAL_SELECT + "WHERE d.id = $1::uuid", deal_id)
    except Exception:
        logger.exception("get_deal failed: id=%s", deal_id)
        raise
    return dict(row) if row else None


async def find_open_deal(phone: str, product: str | None = None) -> dict | None:
    """Последняя незакрытая сделка лида (этого продукта, если задан)."""
    args: list = [phone, list(DEAL_OPEN)]
    where = "d.lead_phone = $1 AND d.status = ANY($2::text[])"
    if product:
        args.append(product)
        where += " AND d.product = $3"
    try:
        row = await _get_pool().fetchrow(_DEAL_SELECT + f"WHERE {where} ORDER BY d.created_at DESC LIMIT 1", *args)
    except Exception:
        logger.exception("find_open_deal failed: phone=%s", phone)
        raise
    return dict(row) if row else None


async def create_deal(phone: str, product: str, **fields) -> dict:
    bad = set(fields) - DEAL_COLUMNS
    if bad:
        raise ValueError(f"unknown deal columns: {bad}")
    cols = ["lead_phone", "product"] + list(fields)
    vals = [phone, product] + list(fields.values())
    ph = ", ".join(f"${i}" for i in range(1, len(vals) + 1))
    try:
        row = await _get_pool().fetchrow(
            f"INSERT INTO deals ({', '.join(cols)}) VALUES ({ph}) RETURNING id", *vals)
    except Exception:
        logger.exception("create_deal failed: phone=%s product=%s", phone, product)
        raise
    return await get_deal(str(row["id"]))


async def update_deal(deal_id: str, **fields) -> dict | None:
    bad = set(fields) - DEAL_COLUMNS
    if bad:
        raise ValueError(f"unknown deal columns: {bad}")
    if not fields:
        return await get_deal(deal_id)
    sets = ", ".join(f"{c} = ${i}" for i, c in enumerate(fields, start=2))
    try:
        row = await _get_pool().fetchrow(
            f"UPDATE deals SET {sets}, updated_at = now() WHERE id = $1::uuid RETURNING id",
            deal_id, *fields.values())
    except Exception:
        logger.exception("update_deal failed: id=%s fields=%s", deal_id, list(fields))
        raise
    return await get_deal(deal_id) if row else None


async def delete_deal(deal_id: str) -> bool:
    try:
        row = await _get_pool().fetchrow("DELETE FROM deals WHERE id = $1::uuid RETURNING id", deal_id)
    except Exception:
        logger.exception("delete_deal failed: id=%s", deal_id)
        raise
    return row is not None


async def list_deals(product: str, *, limit: int = 300) -> list[dict]:
    """Доска сделок одной воронки: открытые — все, закрытые (купил/не купил) — за последние 90 дней."""
    try:
        pool = _get_pool()
        # открытые — все (лимит только закрытым, иначе старые открытые молча пропадали с доски — ревью)
        rows = list(await pool.fetch(
            _DEAL_SELECT + f"WHERE d.product = $1 AND d.status = ANY($2::text[]) AND {sql_no_test('l')} "
            "ORDER BY COALESCE(d.stage_changed_at, d.created_at) DESC LIMIT 5000", product, list(DEAL_OPEN)))
        rows += await pool.fetch(
            _DEAL_SELECT + "WHERE d.product = $1 AND NOT (d.status = ANY($2::text[])) "
            f"AND d.closed_at > now() - interval '90 days' AND {sql_no_test('l')} "
            "ORDER BY d.closed_at DESC LIMIT $3", product, list(DEAL_OPEN), limit)
    except Exception:
        logger.exception("list_deals failed: product=%s", product)
        raise
    return [dict(r) for r in rows]


async def list_deals_export(product: str | None = None) -> list[dict]:
    args: list = []
    where = f"WHERE {sql_no_test('l')} "
    if product:
        args.append(product)
        where += "AND d.product = $1 "
    try:
        rows = await _get_pool().fetch(_DEAL_SELECT + where + "ORDER BY d.created_at DESC LIMIT 20000", *args)
    except Exception:
        logger.exception("list_deals_export failed")
        raise
    return [dict(r) for r in rows]


async def report_deals(start, end) -> dict:
    """Сделки за месяц [start, end) по воронкам — для отчёта (метрики из плана Риты):
    купили/не купили по дате закрытия, сумма договоров, реально получено (по дате оплаты),
    созвонов до покупки, дней от первого сообщения до покупки, купившие из новых лидов месяца, причины."""
    pool = _get_pool()
    try:
        per = [dict(r) for r in await pool.fetch(
            "SELECT product, "
            " count(*) FILTER (WHERE status = 'won' AND closed_at >= $1 AND closed_at < $2) AS won, "
            " count(*) FILTER (WHERE status = 'lost' AND closed_at >= $1 AND closed_at < $2) AS lost, "
            " count(*) FILTER (WHERE status = ANY($3::text[])) AS open_now, "
            " count(*) FILTER (WHERE status = 'won' AND closed_at >= $1 AND closed_at < $2 "
            "   AND EXISTS (SELECT 1 FROM leads l WHERE l.phone = deals.lead_phone "
            "   AND l.created_at >= $1 AND l.created_at < $2)) AS won_new_leads "
            f"FROM deals WHERE {sql_no_test_phone('deals.lead_phone')} GROUP BY product", start, end, list(DEAL_OPEN))]
        value = [dict(r) for r in await pool.fetch(
            "SELECT product, COALESCE(currency, '') AS currency, sum(amount) AS amount FROM deals "
            "WHERE status = 'won' AND closed_at >= $1 AND closed_at < $2 AND amount IS NOT NULL "
            f"AND {sql_no_test_phone('deals.lead_phone')} GROUP BY 1, 2", start, end)]
        # получено — по дате КАЖДОЙ оплаты (deal_payments, 2026-11-28): вторая часть оплаты — в месяц, когда пришла
        received = [dict(r) for r in await pool.fetch(
            "SELECT d.product, COALESCE(d.currency, '') AS currency, sum(p.amount) AS amount "
            "FROM deal_payments p JOIN deals d ON d.id = p.deal_id "
            f"WHERE p.paid_at >= $1 AND p.paid_at < $2 AND {sql_no_test_phone('d.lead_phone')} GROUP BY 1, 2", start, end)]
        speed = [dict(r) for r in await pool.fetch(
            "SELECT d.product, "
            " avg(EXTRACT(epoch FROM d.closed_at - l.created_at) / 86400) AS days_to_close, "
            " avg((SELECT count(*) FROM lead_calls c WHERE c.lead_phone = d.lead_phone AND c.call_at <= d.closed_at "
            "      AND c.outcome IS DISTINCT FROM 'no_show' AND c.outcome IS DISTINCT FROM 'rescheduled')) AS calls_to_close "
            "FROM deals d JOIN leads l ON l.phone = d.lead_phone "
            f"WHERE d.status = 'won' AND d.closed_at >= $1 AND d.closed_at < $2 AND {sql_no_test('l')} "
            "GROUP BY d.product", start, end)]
        reasons = [dict(r) for r in await pool.fetch(
            "SELECT COALESCE(lost_reason, 'other') AS reason, count(*) AS n FROM deals "
            f"WHERE status = 'lost' AND closed_at >= $1 AND closed_at < $2 AND {sql_no_test_phone('deals.lead_phone')} "
            "GROUP BY 1 ORDER BY 2 DESC", start, end)]
    except Exception:
        logger.exception("report_deals failed: %s..%s", start, end)
        raise
    return {"per": per, "value": value, "received": received, "speed": speed, "reasons": reasons}


# ===== Оплаты сделок (migrations/011_deal_payments.sql, владелица 2026-11-28: «частичные оплаты») =====
# Каждая оплата — своя строка: сумма и дата, когда деньги пришли. deals.paid_amount держим равной сумме оплат,
# deals.paid_at — дате первой оплаты (их читают доска и карточка). Отчет «Получено» считает по deal_payments.

class PaidDecrease(ValueError):
    """Новая сумма «оплачено» меньше уже внесенных оплат: уменьшать — удалением оплаты, не правкой суммы."""

    def __init__(self, current):
        super().__init__(f"paid total below payments ({current})")
        self.current = current


async def _sync_paid(conn, deal_id: str) -> None:
    """deals.paid_amount = сумма оплат, paid_at = первая оплата (нет оплат — оба NULL)."""
    await conn.execute(
        "UPDATE deals d SET paid_amount = s.total, paid_at = s.first, updated_at = now() "
        "FROM (SELECT sum(amount) AS total, min(paid_at) AS first FROM deal_payments WHERE deal_id = $1::uuid) s "
        "WHERE d.id = $1::uuid", deal_id)


async def _insert_payment(conn, deal: dict, amount, paid_at, source, created_by, note) -> None:
    await conn.execute(
        "INSERT INTO deal_payments (deal_id, lead_phone, amount, paid_at, source, created_by, note) "
        "VALUES ($1::uuid, $2, $3, COALESCE($4, now()), $5, $6, $7)",
        str(deal["id"]), deal["lead_phone"], amount, paid_at, source, created_by, note)


async def add_deal_payment(deal_id: str, amount, *, paid_at=None, source: str = "crm",
                           created_by: str | None = None, note: str | None = None) -> dict | None:
    """Новая оплата по сделке (amount > 0). Сделки нет — None. Сделка под FOR UPDATE: две оплаты разом не теряются."""
    try:
        async with _get_pool().acquire() as conn:
            async with conn.transaction():
                deal = await conn.fetchrow("SELECT id, lead_phone FROM deals WHERE id = $1::uuid FOR UPDATE", deal_id)
                if not deal:
                    return None
                await _insert_payment(conn, deal, amount, paid_at, source, created_by, note)
                await _sync_paid(conn, deal_id)
    except Exception:
        logger.exception("add_deal_payment failed: deal=%s", deal_id)
        raise
    return await get_deal(deal_id)


async def set_paid_total(deal_id: str, total, *, paid_at=None, source: str = "crm",
                         created_by: str | None = None) -> dict | None:
    """«Оплачено всего = total» (старое поле в CRM и итог созвона): разница с уже внесенным — новая оплата.
    Столько же — ничего. Меньше — PaidDecrease (уменьшают удалением оплаты). Сделки нет — None."""
    try:
        async with _get_pool().acquire() as conn:
            async with conn.transaction():
                deal = await conn.fetchrow("SELECT id, lead_phone FROM deals WHERE id = $1::uuid FOR UPDATE", deal_id)
                if not deal:
                    return None
                cur = await conn.fetchval(
                    "SELECT COALESCE(sum(amount), 0) FROM deal_payments WHERE deal_id = $1::uuid", deal_id)
                if total < cur:
                    raise PaidDecrease(cur)
                if total > cur:
                    await _insert_payment(conn, deal, total - cur, paid_at, source, created_by, None)
                    await _sync_paid(conn, deal_id)
    except PaidDecrease:
        raise
    except Exception:
        logger.exception("set_paid_total failed: deal=%s", deal_id)
        raise
    return await get_deal(deal_id)


async def delete_deal_payment(deal_id: str, payment_id: int) -> dict | None:
    """Удалить ошибочную оплату и пересчитать «оплачено». Нет такой оплаты у этой сделки — None."""
    try:
        async with _get_pool().acquire() as conn:
            async with conn.transaction():
                deal = await conn.fetchrow("SELECT id FROM deals WHERE id = $1::uuid FOR UPDATE", deal_id)
                if not deal:
                    return None
                row = await conn.fetchrow(
                    "DELETE FROM deal_payments WHERE id = $1 AND deal_id = $2::uuid RETURNING id", payment_id, deal_id)
                if not row:
                    return None
                await _sync_paid(conn, deal_id)
    except Exception:
        logger.exception("delete_deal_payment failed: deal=%s payment=%s", deal_id, payment_id)
        raise
    return await get_deal(deal_id)


async def list_deal_payments(deal_ids: list[str]) -> dict[str, list[dict]]:
    """Оплаты по сделкам {deal_id: [оплаты по дате]} — для карточки лида и Excel."""
    if not deal_ids:
        return {}
    try:
        rows = await _get_pool().fetch(
            "SELECT id, deal_id, amount, paid_at, source, created_by, note FROM deal_payments "
            "WHERE deal_id = ANY($1::uuid[]) ORDER BY paid_at, id", deal_ids)
    except Exception:
        logger.exception("list_deal_payments failed: n=%d", len(deal_ids))
        raise
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(str(r["deal_id"]), []).append(dict(r))
    return out


# ===== Утренние сводки в Telegram (digest.py, документ Риты, 2026-11-28) =====

async def digest_calls(start, end) -> list[dict]:
    """Звонки в промежутке [start, end): кто, когда, кто ведет."""
    try:
        rows = await _get_pool().fetch(
            "SELECT phone, COALESCE(name, whatsapp_name) AS name, videocall_at, "
            "extra_data->>'videocall_assignee' AS assignee, extra_data->>'owner' AS owner "
            f"FROM leads WHERE videocall_at >= $1 AND videocall_at < $2 AND {sql_no_test('leads')} ORDER BY videocall_at",
            start, end)
    except Exception:
        logger.exception("digest_calls failed")
        raise
    return [dict(r) for r in rows]


# ── Свои фоллоу апы из CRM (seguimientos.py, 2026-12-02) ──
# Отметка «этот фоллоу ап ушел» — в leads.extra_data.cfu: {"<id правила>": "<когда>"}, схему не трогаем.

def _cfu_where(trigger: str) -> str:
    """Условие «пора» для правила: тишина лида N дней или N дней на этапе; порог пересечен за последние window дней
    (новое правило не будит тех, кто молчит месяцами)."""
    if trigger == "stage":
        return ("(SELECT max(fe.changed_at) FROM funnel_events fe WHERE fe.lead_phone = l.phone "
                "AND fe.to_stage = l.funnel_stage) BETWEEN now() - make_interval(days => $4::int + $5::int) "
                "AND now() - make_interval(days => $4::int) "
                "AND (l.last_inbound_at IS NULL OR l.last_inbound_at <= now() - interval '12 hours')")
    return ("l.last_inbound_at BETWEEN now() - make_interval(days => $4::int + $5::int) AND now() - make_interval(days => $4::int)")


async def cfu_candidates(rule_id: str, interest: str, stages: list[str], trigger: str, days: int,
                         window_days: int = 14, limit: int = 50, count_only: bool = False,
                         exclude: list[str] | None = None):
    """Кому сейчас уйдет свой фоллоу ап: Telegram, бот отвечает сам (не человек), не «не писать», не клиент,
    подходит интерес и этап, пора по условию, этот фоллоу ап ему еще не уходил, за 20 часов бот ему не писал."""
    interest_sql = "($2::text = 'any' OR l.interest = $2::text OR l.interest = 'both')"
    sql_from = (
        "FROM leads l WHERE l.phone LIKE 'tg\\_%' AND COALESCE(l.do_not_contact, false) = false "
        "AND COALESCE(l.mode, 'auto') = 'auto' "
        "AND NOT EXISTS (SELECT 1 FROM bot_whitelist w WHERE w.phone = l.phone) "
        f"AND {interest_sql} AND (cardinality($3::text[]) = 0 OR l.funnel_stage = ANY($3::text[])) "
        # без выбранного этапа — не тем, кого бот не догоняет (exclude); «не подошел» — никогда
        "AND (cardinality($3::text[]) > 0 OR NOT (COALESCE(l.funnel_stage, 'new') = ANY($7::text[]))) "
        "AND COALESCE(l.funnel_stage, 'new') <> 'rejected' "
        # Instagram вместо фото ждет проверки человеком — бот молчит (2026-11-27)
        "AND (l.extra_data->'red_pendiente' IS NULL OR l.photo_received IS TRUE) "
        "AND (l.extra_data->'foto_pendiente' IS NULL OR l.photo_received IS TRUE) "
        "AND NOT (COALESCE(l.extra_data->'cfu', '{}'::jsonb) ? $1::text) "
        "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.lead_phone = l.phone AND m.direction = 'outbound' "
        "AND m.created_at > now() - interval '20 hours') "
        f"AND {_cfu_where(trigger)}")
    args = (rule_id, interest, list(stages or []), int(days), int(window_days))
    ex = list(exclude or [])
    try:
        if count_only:
            return int(await _get_pool().fetchval("SELECT count(*) " + sql_from + " AND $6::int >= 0",
                                                  *args, 0, ex) or 0)
        rows = await _get_pool().fetch(
            "SELECT l.phone, l.name, l.whatsapp_name, l.interest, l.funnel_stage, l.selected_service " + sql_from
            + " ORDER BY l.last_inbound_at NULLS LAST LIMIT $6::int", *args, int(limit), ex)
    except Exception:
        logger.exception("cfu_candidates failed: rule=%s", rule_id)
        raise
    return [dict(r) for r in rows]


async def cfu_mark(phone: str, rule_id: str) -> None:
    """Отметить: свой фоллоу ап rule_id ушел лиду (больше не шлем)."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) || jsonb_build_object('cfu', "
            "COALESCE(extra_data->'cfu', '{}'::jsonb) || jsonb_build_object($2::text, now()::text)) WHERE phone = $1",
            phone, rule_id)
    except Exception:
        logger.exception("cfu_mark failed: phone=%s rule=%s", phone, rule_id)
        raise


async def cfu_stats() -> dict[str, dict]:
    """Сколько ушло по каждому своему фоллоу апу: всего и за 7 дней."""
    try:
        rows = await _get_pool().fetch(
            "SELECT k AS id, count(*) AS total, count(*) FILTER (WHERE v::timestamptz > now() - interval '7 days') AS week "
            "FROM leads l, jsonb_each_text(COALESCE(l.extra_data->'cfu', '{}'::jsonb)) AS e(k, v) GROUP BY k")
    except Exception:
        logger.exception("cfu_stats failed")
        raise
    return {r["id"]: {"total": int(r["total"]), "week": int(r["week"])} for r in rows}


async def deals_esperando_pago(event_date: str | None = None, desde: datetime | None = None) -> list[dict]:
    """Ивент: был звонок, ждет оплаты (сделка event в proposal) — для напоминаний через 2 и 5 дней (tras_llamada).

    event_date — дата текущего ивента, desde — когда он объявлен (memory.evento_desde). Не шлем «оплати» (2026-12-11):
    - купившему билет на ЭТОТ ивент (sql_boleto_evento) или после этого звонка (сделка «купил» позже). Раньше
      исключали по стадии «Купил билет» — и покупатель прошлого ивента не получал напоминаний о новом;
    - написавшему «ya pagué» по этому ивенту (extra_data.pago_avisado, ставит main._payment_reply): бот ответил
      «Ahora lo confirmo y te escribo», ждет подтверждения. Прежняя проверка extra_data.rag_estado.ya_hecho была
      мертвой: rag_estado — отдельная колонка, и ya_hecho в ней не хранится;
    - если за 20 часов лиду уже что-то уходило (sql_sin_salientes_20h) — напоминание уйдет на следующем тике.
    Срок давности и «тот же ивент» (d.event_date) проверяет tras_llamada.run."""
    fecha = _fecha_iso(event_date)
    try:
        rows = await _get_pool().fetch(
            "SELECT d.id, d.lead_phone AS phone, d.stage_changed_at, d.event_date, "
            "COALESCE(l.name, l.whatsapp_name) AS name, l.extra_data, l.selected_service, l.mode "
            "FROM deals d JOIN leads l ON l.phone = d.lead_phone "
            "WHERE d.product = 'event' AND d.status = 'proposal' AND d.stage_changed_at IS NOT NULL "
            "AND COALESCE(l.do_not_contact, false) = false "
            "AND NOT EXISTS (SELECT 1 FROM bot_whitelist w WHERE w.phone = l.phone) "
            # уже купил (другой записью «Ивент» после звонка или билет на этот ивент) — «оплати» не шлем
            "AND NOT EXISTS (SELECT 1 FROM deals w2 WHERE w2.lead_phone = l.phone AND w2.product = 'event' "
            "AND w2.status = 'won' AND w2.closed_at >= d.stage_changed_at) "
            f"AND NOT {sql_boleto_evento('l', '$1', '$2')} "
            f"AND NOT {sql_pago_avisado('l', '$1')} "
            # «no puedo» после звонка — лист ожидания, «¿te animas a venir?» не шлем (ревью 2026-12-11)
            f"AND NOT {sql_en_espera('l', '$2')} "
            f"AND {sql_sin_salientes_20h('l')} "
            "AND l.phone LIKE 'tg\\_%' ORDER BY d.stage_changed_at", fecha, desde)
    except Exception:
        logger.exception("deals_esperando_pago failed")
        raise
    return [dict(r) for r in rows]


async def marcar_pago_avisado(phone: str, event_date: str | None) -> None:
    """Лид написал «ya pagué» / прислал чек, бот ответил «Ahora lo confirmo y te escribo» → extra_data.pago_avisado
    = {at, event_date}. До подтверждения оплаты рассылки (после звонка, T-1, день ивента) не продают ему билет этого
    ивента. В истории это видно только по тексту ответа (memory.ya_hecho.pago_avisado) — планировщику нужна отметка."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = COALESCE(extra_data, '{}'::jsonb) || jsonb_build_object('pago_avisado', "
            "jsonb_build_object('at', now()::text, 'event_date', $2::text)), updated_at = now() WHERE phone = $1",
            phone, _fecha_iso(event_date))
    except Exception:
        logger.exception("marcar_pago_avisado failed: phone=%s", phone)
        raise


async def marcar_tras_llamada(phone: str, deal_id: str, dia: int) -> None:
    """Напоминание «через N дней после звонка» по этой сделке ушло: extra_data.tras_llamada[deal][dia]."""
    try:
        await _get_pool().execute(
            "UPDATE leads SET extra_data = jsonb_set(COALESCE(extra_data, '{}'::jsonb), '{tras_llamada}', "
            "COALESCE(extra_data->'tras_llamada', '{}'::jsonb) || jsonb_build_object($2::text, "
            "COALESCE(extra_data->'tras_llamada'->$2::text, '{}'::jsonb) || jsonb_build_object($3::text, now()::text))) "
            "WHERE phone = $1", phone, str(deal_id), str(dia))
    except Exception:
        logger.exception("marcar_tras_llamada failed: %s", phone)
        raise


async def calls_to_ask(start, end) -> list[dict]:
    """Звонки, начавшиеся в [start, end): кому спросить «Как прошел созвон?» (post_call, 2026-12-02).
    Тестовые не исключаем: тестеры так видят, как это работает."""
    try:
        rows = await _get_pool().fetch(
            "SELECT phone, COALESCE(name, whatsapp_name) AS name, videocall_at, interest, "
            "extra_data->>'videocall_assignee' AS assignee, extra_data->>'owner' AS owner "
            "FROM leads WHERE videocall_at >= $1 AND videocall_at < $2 ORDER BY videocall_at", start, end)
    except Exception:
        logger.exception("calls_to_ask failed")
        raise
    return [dict(r) for r in rows]


async def photo_review_count() -> int:
    """Сколько лидов ждут проверки фото человеком (Vision «manual») или одобрения Instagram вместо фото."""
    try:
        return int(await _get_pool().fetchval(
            f"SELECT count(*) FROM leads l WHERE l.photo_received IS NOT TRUE AND {sql_trabajo('l')} "
            "AND COALESCE(l.do_not_contact, false) = false AND (l.extra_data->'red_pendiente' IS NOT NULL "
            "OR EXISTS (SELECT 1 FROM lead_photos p WHERE p.lead_phone = l.phone AND p.vision_verdict = 'manual' "
            "AND p.received_at > now() - interval '14 days'))") or 0)
    except Exception:
        logger.exception("photo_review_count failed")
        raise


async def digest_totals(start, end, exclude_phones: list[str] | None = None) -> dict:
    """Итоги за [start, end): новые лиды, проведенные звонки, покупки, пришедшие деньги (по валютам), источники."""
    ex = list(exclude_phones or [])
    pool = _get_pool()
    try:
        # клиенты агентства (whitelist) — не новые лиды
        new = int(await pool.fetchval(
            "SELECT count(*) FROM leads l WHERE l.created_at >= $1 AND l.created_at < $2 "
            f"AND NOT (l.phone = ANY($3::text[])) AND NOT EXISTS (SELECT 1 FROM bot_whitelist w WHERE {_WL_JOIN})",
            start, end, ex) or 0)
        # звонки, что были: записанные на этот промежуток (итог могли еще не отметить) или с итогом «был»
        calls = int(await pool.fetchval(
            "SELECT count(DISTINCT phone) FROM ("
            f" SELECT phone FROM leads WHERE videocall_at >= $1 AND videocall_at < $2 AND {sql_no_test('leads')} "
            " UNION SELECT lead_phone FROM lead_calls WHERE call_at >= $1 AND call_at < $2 "
            "   AND outcome IS NOT NULL AND outcome NOT IN ('no_show', 'rescheduled') "
            f"   AND {sql_no_test_phone('lead_calls.lead_phone')}) x", start, end) or 0)
        won = [dict(r) for r in await pool.fetch(
            "SELECT product, count(*) AS n FROM deals WHERE status = 'won' AND closed_at >= $1 AND closed_at < $2 "
            f"AND {sql_no_test_phone('deals.lead_phone')} GROUP BY 1", start, end)]
        money = [dict(r) for r in await pool.fetch(
            "SELECT COALESCE(d.currency, '') AS currency, sum(p.amount) AS amount FROM deal_payments p "
            "JOIN deals d ON d.id = p.deal_id WHERE p.paid_at >= $1 AND p.paid_at < $2 "
            f"AND {sql_no_test_phone('d.lead_phone')} GROUP BY 1", start, end)]
        sources = [dict(r) for r in await pool.fetch(
            "SELECT COALESCE(NULLIF(source_campaign, ''), '') AS code, count(*) AS n FROM leads "
            "WHERE created_at >= $1 AND created_at < $2 AND NOT (phone = ANY($3::text[])) GROUP BY 1 ORDER BY 2 DESC",
            start, end, ex)]
    except Exception:
        logger.exception("digest_totals failed")
        raise
    return {"new": new, "calls": calls, "won": won, "money": money, "sources": sources}


# ===== Отчет: утренние подтверждения и «лиды месяца» (документ Риты, 2026-11-28) =====

async def report_confirmations(start, end) -> dict:
    """Утренние подтверждения по звонкам месяца (время звонка в [start, end)): сколько отправили и чем кончилось —
    последний ответ по каждому звонку. История — events «call_confirm» (пишется с 2026-11-28)."""
    try:
        rows = await _get_pool().fetch(
            "WITH ev AS (SELECT lead_phone, meta->>'estado' AS e, meta->>'at' AS at, created_at FROM events "
            # CASE — приведение только у «call_confirm» (Postgres не обещает порядок проверок в AND)
            f"  WHERE event_type = 'call_confirm' AND {sql_no_test_phone('events.lead_phone')} "
            "  AND CASE WHEN event_type = 'call_confirm' THEN (meta->>'at')::timestamptz END >= $1 "
            "  AND CASE WHEN event_type = 'call_confirm' THEN (meta->>'at')::timestamptz END < $2), "
            "last AS (SELECT DISTINCT ON (lead_phone, at) e FROM ev WHERE e <> 'enviado' "
            "  ORDER BY lead_phone, at, created_at DESC) "
            "SELECT 'enviado' AS e, count(*) AS n FROM (SELECT DISTINCT lead_phone, at FROM ev WHERE e = 'enviado') s "
            "UNION ALL SELECT e, count(*) FROM last GROUP BY e", start, end)
    except Exception:
        logger.exception("report_confirmations failed")
        raise
    return {r["e"]: int(r["n"]) for r in rows}


async def report_cohort(start, end, exclude_phones: list[str] | None = None) -> dict:
    """«Лиды месяца»: кто пришел в [start, end) — сколько дошли до звонка и сколько купили (когда угодно позже).
    Клиенты агентства и тестовые номера не считаются."""
    try:
        row = await _get_pool().fetchrow(
            "SELECT count(*) AS leads, "
            " count(*) FILTER (WHERE l.videocall_at IS NOT NULL OR EXISTS (SELECT 1 FROM lead_calls c "
            "   WHERE c.lead_phone = l.phone) OR EXISTS (SELECT 1 FROM funnel_events f WHERE f.lead_phone = l.phone "
            "   AND f.to_stage = 'videocall_set')) AS call, "
            " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM deals d WHERE d.lead_phone = l.phone AND d.status = 'won' "
            "   AND d.product = 'agency')) AS won_agency, "
            " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM deals d WHERE d.lead_phone = l.phone AND d.status = 'won' "
            "   AND d.product = 'event')) AS won_event "
            "FROM leads l WHERE l.created_at >= $1 AND l.created_at < $2 AND NOT (l.phone = ANY($3::text[])) "
            f"AND {sql_no_test('l')} AND NOT EXISTS (SELECT 1 FROM bot_whitelist w WHERE {_WL_JOIN})",
            start, end, list(exclude_phones or []))
    except Exception:
        logger.exception("report_cohort failed")
        raise
    return {k: int(row[k] or 0) for k in ("leads", "call", "won_agency", "won_event")}


# ===== Дубли лидов (документ Риты, 2026-11-28): один человек написал и в Telegram, и с телефона =====

def _digits10(v: str | None) -> str | None:
    d = re.sub(r"\D", "", v or "")
    return d[-10:] if len(d) >= 10 else None


async def find_duplicates(phone: str) -> list[dict]:
    """Возможные дубли лида: тот же номер (ключ wa_ или номер, который дал лид из Telegram), та же почта,
    или то же имя и возраст. У каждого — по чему совпал."""
    pool = _get_pool()
    try:
        main = await pool.fetchrow("SELECT phone, name, whatsapp_name, age, email, extra_data FROM leads WHERE phone = $1",
                                   phone)
        if not main:
            return []
        extra = main["extra_data"] if isinstance(main["extra_data"], dict) else {}
        nums = [n for n in {_digits10(main["phone"]) if not main["phone"].startswith("tg_") else None,
                            _digits10(extra.get("contact_phone"))} if n]
        email = (main["email"] or "").strip().lower() or None
        name = " ".join((main["name"] or main["whatsapp_name"] or "").strip().lower().split())
        name = name if len(name.split()) >= 2 else None     # одно имя «juan» — слишком слабый признак
        rows = await pool.fetch(
            "SELECT l.phone, COALESCE(l.name, l.whatsapp_name) AS name, l.age, l.email, l.funnel_stage, "
            "l.last_inbound_at, l.created_at, "
            " (CASE WHEN l.phone LIKE 'tg\\_%' THEN NULL ELSE right(regexp_replace(l.phone, '[^0-9]', '', 'g'), 10) END "
            "   = ANY($2::text[]) OR right(regexp_replace(COALESCE(l.extra_data->>'contact_phone', ''), '[^0-9]', '', 'g'), 10) "
            "   = ANY($2::text[])) AS by_phone, "
            " ($3::text IS NOT NULL AND lower(trim(l.email)) = $3) AS by_email, "
            " ($4::text IS NOT NULL AND $5::int IS NOT NULL "
            "   AND regexp_replace(lower(trim(COALESCE(l.name, l.whatsapp_name))), '\\s+', ' ', 'g') = $4 "
            "   AND l.age = $5) AS by_name "
            # клиентов агентства (whitelist) не предлагаем: их ведет Аня, бот им молчит
            f"FROM leads l WHERE l.phone <> $1 AND {sql_no_test('l')} "
            f"AND NOT EXISTS (SELECT 1 FROM bot_whitelist w WHERE {_WL_JOIN})",
            phone, nums, email, name, main["age"])
    except Exception:
        logger.exception("find_duplicates failed: phone=%s", phone)
        raise
    out = []
    for r in rows:
        reasons = [k for k, f in (("phone", r["by_phone"]), ("email", r["by_email"]), ("name", r["by_name"])) if f]
        if reasons:
            out.append({**{k: r[k] for k in ("phone", "name", "age", "email", "funnel_stage", "last_inbound_at",
                                              "created_at")}, "reasons": reasons})
    return out[:10]


# таблицы с историей лида: при объединении строки переезжают на основную карточку
_MERGE_TABLES = ("messages", "events", "funnel_events", "lead_notes", "lead_photos", "lead_calls", "lead_tasks",
                 "deals", "deal_payments", "manager_actions", "broadcast_recipients")
# очереди второй карточки (неотправленное под ее канал) не переносим — удаляем (ревью 2026-11-28)
_MERGE_DROP = ("outbox_messages", "conversation_jobs")
# порядок этапов: из двух карточек берем более продвинутый
_STAGE_ORDER = ("new", "qualifying", "photo_pending", "qualified", "pitched", "videocall_set", "nurture",
                "event_attended", "client_agency", "rejected", "lost")
# поля, которые берем у второй карточки, если в основной пусто
_MERGE_FILL = ("name", "last_name", "age", "profession", "is_single", "city", "country", "email", "date_of_birth",
               "marital_status", "interest", "source_campaign", "desired_partner_age", "selected_service",
               "business_link")
_MERGE_CALL = ("videocall_at", "videocall_event_id", "videocall_reminded_at")   # одним блоком


async def merge_leads(main: str, other: str) -> dict | None:
    """Объединить other в main: вся история (переписка, заметки, звонки, сделки, задачи…) — в main, пустые поля
    main — из other, other удаляется. Одна транзакция, обе строки под FOR UPDATE. Нет одной из карточек — None.
    Снимок удаленной карточки — в events «merged» у main (чтобы было видно, что слили)."""
    try:
        async with _get_pool().acquire() as conn:
            async with conn.transaction():
                rows = {r["phone"]: dict(r) for r in await conn.fetch(
                    "SELECT * FROM leads WHERE phone = ANY($1::text[]) FOR UPDATE", [main, other])}
                if main not in rows or other not in rows or main == other:
                    return None
                a, b = rows[main], rows[other]
                # сообщения: пара (лид, внешний id) уникальна — совпавшие (то же сообщение дважды) не переносим
                await conn.execute(
                    "DELETE FROM messages m WHERE m.lead_phone = $2 AND m.external_message_id IS NOT NULL "
                    "AND EXISTS (SELECT 1 FROM messages x WHERE x.lead_phone = $1 "
                    "AND x.external_message_id = m.external_message_id)", main, other)
                for t in _MERGE_DROP:
                    await conn.execute(f"DELETE FROM {t} WHERE lead_phone = $1", other)
                for t in _MERGE_TABLES:
                    await conn.execute(f"UPDATE {t} SET lead_phone = $1 WHERE lead_phone = $2", main, other)
                fill = {k: b[k] for k in _MERGE_FILL if a.get(k) in (None, "") and b.get(k) not in (None, "")}
                if a.get("videocall_at") is None and b.get("videocall_at") is not None:
                    fill.update({k: b.get(k) for k in _MERGE_CALL})
                sa, sb = a.get("funnel_stage") or "new", b.get("funnel_stage") or "new"
                if sb in _STAGE_ORDER and (sa not in _STAGE_ORDER or _STAGE_ORDER.index(sb) > _STAGE_ORDER.index(sa)):
                    fill["funnel_stage"] = sb
                if b.get("mode") == "manual" and a.get("mode") != "manual":
                    fill["mode"] = "manual"                 # вторую вел человек — и эту ведет человек
                    fill["manual_until"] = b.get("manual_until")
                ea = a["extra_data"] if isinstance(a.get("extra_data"), dict) else {}
                eb = b["extra_data"] if isinstance(b.get("extra_data"), dict) else {}
                aliases = sorted(set(ea.get("merged_aliases") or []) | set(eb.get("merged_aliases") or []) | {other})
                sets = ["extra_data = $2::jsonb", "photo_received = (photo_received IS TRUE OR $3)",
                        "do_not_contact = (COALESCE(do_not_contact, false) OR $4)",
                        "created_at = LEAST(created_at, $5)", "last_inbound_at = GREATEST(last_inbound_at, $6)",
                        # сводка памяти бота описывала одну карточку — пересоберется по общей истории
                        "memoria_resumen = NULL", "memoria_hasta_message_id = NULL", "memoria_mensajes = NULL",
                        "memoria_updated_at = NULL", "updated_at = now()"]
                args: list = [main, {**eb, **ea, "merged_aliases": aliases}, bool(b.get("photo_received")),
                              bool(b.get("do_not_contact")), b["created_at"], b.get("last_inbound_at")]
                for k, v in fill.items():
                    args.append(v)
                    sets.append(f"{k} = ${len(args)}")
                await conn.execute(f"UPDATE leads SET {', '.join(sets)} WHERE phone = $1", *args)
                await conn.execute(
                    "INSERT INTO events (lead_phone, event_type, meta) VALUES ($1, 'merged', $2::jsonb)", main,
                    {"from": other, "name": b.get("name") or b.get("whatsapp_name"), "stage": b.get("funnel_stage"),
                     "filled": sorted(fill)})
                await conn.execute("DELETE FROM leads WHERE phone = $1", other)
    except Exception:
        logger.exception("merge_leads failed: %s <- %s", main, other)
        raise
    return {"main": main, "merged": other, "filled": sorted(fill)}
