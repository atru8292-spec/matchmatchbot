"""Тесты слоя db.py — только моки, без реального Postgres.

Подменяем db._pool на FakePool (fetchrow/fetch = AsyncMock).
Проверяем: корректность SQL-подстрок, порядок параметров,
идемпотентность insert_message, whitelist-защиту upsert/update.
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

import db


# ---------------------------------------------------------------------------
# Вспомогательный класс и фикстура
# ---------------------------------------------------------------------------


class FakePool:
    """Заглушка asyncpg.Pool: fetchrow, fetch, execute и fetchval — AsyncMock."""

    def __init__(self):
        self.fetchrow = AsyncMock()
        self.fetch = AsyncMock()
        self.execute = AsyncMock()   # нужен для block_lead / touch_last_inbound
        self.fetchval = AsyncMock()  # нужен для count_recent_photos / get_scenario_title


@pytest.fixture()
def pool():
    """Подменить db._pool на FakePool на время одного теста."""
    fake = FakePool()
    original = db._pool
    db._pool = fake
    yield fake
    db._pool = original


# ---------------------------------------------------------------------------
# _get_pool
# ---------------------------------------------------------------------------


class TestGetPool:
    def test_raises_runtime_error_when_pool_is_none(self):
        """db._pool is None → _get_pool() поднимает RuntimeError."""
        original = db._pool
        db._pool = None
        try:
            with pytest.raises(RuntimeError, match="init_pool"):
                db._get_pool()
        finally:
            db._pool = original


# ---------------------------------------------------------------------------
# get_lead_by_phone
# ---------------------------------------------------------------------------


class TestGetLeadByPhone:
    async def test_returns_dict_when_row_found(self, pool):
        """fetchrow вернул строку-заглушку → результат dict с теми же полями."""
        fake_row = {"phone": "521234567890", "name": "Carlos", "age": 35}
        pool.fetchrow.return_value = fake_row

        result = await db.get_lead_by_phone("521234567890")

        assert isinstance(result, dict)
        assert result["phone"] == "521234567890"
        assert result["name"] == "Carlos"

    async def test_returns_none_when_not_found(self, pool):
        """fetchrow вернул None (лида нет) → результат None."""
        pool.fetchrow.return_value = None

        result = await db.get_lead_by_phone("521234567890")

        assert result is None

    async def test_phone_passed_as_separate_arg_not_in_sql(self, pool):
        """phone не вставляется в строку SQL, а передаётся отдельным параметром $1."""
        pool.fetchrow.return_value = None
        phone = "521234567890"

        await db.get_lead_by_phone(phone)

        sql, *params = pool.fetchrow.call_args.args
        # Сам номер не должен фигурировать в тексте запроса
        assert phone not in sql
        # Плейсхолдер присутствует
        assert "$1" in sql
        # Номер — первый позиционный параметр (список форм номера), точный — вторым
        assert params[0] == ["wa_" + phone]
        assert params[1] == phone

    async def test_mexican_both_forms_searched(self, pool):
        """wa_52… и wa_521… — один номер: ищем по обеим формам, точная приоритетнее."""
        pool.fetchrow.return_value = None
        await db.get_lead_by_phone("wa_525512345678")
        sql, *params = pool.fetchrow.call_args.args
        assert "ANY" in sql
        assert set(params[0]) == {"wa_5215512345678", "wa_525512345678"}


# ---------------------------------------------------------------------------
# upsert_lead
# ---------------------------------------------------------------------------


class TestUpsertLead:
    async def test_returns_dict_with_valid_fields(self, pool):
        """Валидные поля → upsert_lead возвращает dict."""
        pool.fetchrow.return_value = {"phone": "wa_1", "name": "Juan", "age": 35}

        result = await db.upsert_lead("wa_1", name="Juan", age=35)

        assert isinstance(result, dict)
        assert result["name"] == "Juan"

    async def test_sql_contains_on_conflict_and_excluded_cols(self, pool):
        """SQL содержит ON CONFLICT (phone) DO UPDATE, EXCLUDED.name, EXCLUDED.age, updated_at = now()."""
        pool.fetchrow.return_value = {"phone": "wa_1", "name": "Juan", "age": 35}

        await db.upsert_lead("wa_1", name="Juan", age=35)

        sql = pool.fetchrow.call_args.args[0]
        assert "ON CONFLICT (phone) DO UPDATE" in sql
        assert "EXCLUDED.name" in sql
        assert "EXCLUDED.age" in sql
        assert "updated_at = now()" in sql
        assert "RETURNING" in sql

    async def test_params_order_phone_first_then_field_values(self, pool):
        """phone=$1 первый, потом значения полей в порядке передачи."""
        pool.fetchrow.return_value = {"phone": "wa_1", "name": "Juan", "age": 35}

        await db.upsert_lead("wa_1", name="Juan", age=35)

        _, *params = pool.fetchrow.call_args.args
        assert params[0] == "wa_1"    # phone → $1
        assert params[1] == "Juan"    # name  → $2
        assert params[2] == 35        # age   → $3

    async def test_empty_fields_no_excluded_only_updated_at(self, pool):
        """Пустой upsert (только phone) → DO UPDATE SET updated_at = now() без EXCLUDED."""
        pool.fetchrow.return_value = {"phone": "wa_1"}

        await db.upsert_lead("wa_1")

        sql = pool.fetchrow.call_args.args[0]
        assert "ON CONFLICT (phone) DO UPDATE" in sql
        assert "EXCLUDED." not in sql
        assert "updated_at = now()" in sql

    async def test_injection_column_raises_value_error(self, pool):
        """Имя колонки вне whitelist → ValueError, fetchrow не вызван."""
        with pytest.raises(ValueError, match="Недопустимые колонки"):
            await db.upsert_lead("wa_1", **{"age; DROP TABLE leads": 1})

        pool.fetchrow.assert_not_called()

    async def test_unknown_column_raises_value_error(self, pool):
        """Произвольное несуществующее поле → ValueError до вызова fetchrow."""
        with pytest.raises(ValueError):
            await db.upsert_lead("wa_1", totally_unknown_column=42)

        pool.fetchrow.assert_not_called()


# ---------------------------------------------------------------------------
# insert_message
# ---------------------------------------------------------------------------


class TestInsertMessage:
    async def test_with_external_id_returns_true(self, pool):
        """external_message_id задан, fetchrow вернул строку → True (вставлено)."""
        pool.fetchrow.return_value = {"id": 7}

        result = await db.insert_message(
            "wa_1", "inbound", "lead", "Hola",
            external_message_id="ext-001",
        )

        assert result is True

    async def test_with_external_id_sql_has_lead_phone_conflict(self, pool):
        """SQL содержит ON CONFLICT (lead_phone, external_message_id) DO NOTHING."""
        pool.fetchrow.return_value = {"id": 7}

        await db.insert_message(
            "wa_1", "inbound", "lead", "Hola",
            external_message_id="ext-001",
        )

        sql = pool.fetchrow.call_args.args[0]
        assert "ON CONFLICT (lead_phone, external_message_id) DO NOTHING" in sql

    async def test_duplicate_returns_false(self, pool):
        """DO NOTHING (дубль) — fetchrow вернул None → функция вернула False."""
        pool.fetchrow.return_value = None

        result = await db.insert_message(
            "wa_1", "inbound", "lead", "Hola",
            external_message_id="ext-001",
        )

        assert result is False

    async def test_message_uid_conflict_when_no_external_id(self, pool):
        """Нет external_message_id, есть message_uid → ON CONFLICT (message_uid) DO NOTHING."""
        pool.fetchrow.return_value = {"id": 8}

        await db.insert_message(
            "wa_1", "inbound", "lead", "Hola",
            message_uid="uid-abc",
        )

        sql = pool.fetchrow.call_args.args[0]
        assert "ON CONFLICT (message_uid) DO NOTHING" in sql
        assert "ON CONFLICT (lead_phone, external_message_id)" not in sql

    async def test_no_conflict_clause_without_any_id(self, pool):
        """Без external_message_id и message_uid — ON CONFLICT отсутствует в SQL."""
        pool.fetchrow.return_value = {"id": 9}

        await db.insert_message("wa_1", "inbound", "lead", "Hola")

        sql = pool.fetchrow.call_args.args[0]
        assert "ON CONFLICT" not in sql

    async def test_unique_violation_by_other_index_returns_false(self, pool):
        """Конфликт по ДРУГОМУ UNIQUE (заданы оба ID, дубль по message_uid):
        ON CONFLICT нацелен на (lead_phone, external_message_id), Postgres поднимает
        UniqueViolationError — функция должна вернуть False (тоже дубль), не пробросить."""
        from asyncpg.exceptions import UniqueViolationError
        pool.fetchrow.side_effect = UniqueViolationError("duplicate message_uid")

        result = await db.insert_message(
            "wa_1", "outbound", "anna", "Hola",
            external_message_id="ext-002", message_uid="uid-dup",
        )

        assert result is False

    async def test_meta_dict_passed_as_dict_not_json_string(self, pool):
        """meta=dict попадает в args как dict (кодек asyncpg делает jsonb), не строка."""
        pool.fetchrow.return_value = {"id": 10}
        meta_data = {"channel": "whatsapp", "score": 5}

        await db.insert_message(
            "wa_1", "inbound", "lead", "Hola",
            meta=meta_data,
        )

        _, *params = pool.fetchrow.call_args.args
        # dict должен присутствовать среди параметров
        assert meta_data in params
        # и это именно dict, а не JSON-строка
        meta_param = next(p for p in params if isinstance(p, dict))
        assert meta_param == meta_data

    async def test_base_columns_present_in_insert_sql(self, pool):
        """lead_phone, direction, sender, text, processed всегда в INSERT."""
        pool.fetchrow.return_value = {"id": 11}

        await db.insert_message("wa_1", "inbound", "lead", "Hola")

        sql = pool.fetchrow.call_args.args[0]
        for col in ("lead_phone", "direction", "sender", "text", "processed"):
            assert col in sql, f"Ожидали колонку {col!r} в SQL INSERT"


# ---------------------------------------------------------------------------
# get_conversation_history
# ---------------------------------------------------------------------------


class TestGetConversationHistory:
    async def test_returns_list_of_dicts(self, pool):
        """fetch вернул 2 записи → список из 2 dict."""
        pool.fetch.return_value = [
            {"id": 1, "lead_phone": "wa_1", "text": "Hola"},
            {"id": 2, "lead_phone": "wa_1", "text": "Soy Carlos"},
        ]

        result = await db.get_conversation_history("wa_1")

        assert isinstance(result, list)
        assert len(result) == 2
        assert all(isinstance(r, dict) for r in result)

    async def test_sql_has_order_by_created_at_asc(self, pool):
        """SQL содержит ORDER BY created_at ASC."""
        pool.fetch.return_value = []

        await db.get_conversation_history("wa_1")

        sql = pool.fetch.call_args.args[0]
        assert "ORDER BY created_at ASC" in sql

    async def test_sql_has_limit_placeholder(self, pool):
        """SQL содержит LIMIT $2."""
        pool.fetch.return_value = []

        await db.get_conversation_history("wa_1")

        sql = pool.fetch.call_args.args[0]
        assert "LIMIT $2" in sql

    async def test_phone_and_limit_in_args(self, pool):
        """phone передаётся как $1, limit как $2 в отдельных позиционных аргументах."""
        pool.fetch.return_value = []

        await db.get_conversation_history("wa_1", limit=10)

        _, *params = pool.fetch.call_args.args
        assert params[0] == "wa_1"
        assert params[1] == 10

    async def test_default_limit_is_30(self, pool):
        """Без явного limit используется дефолт 30."""
        pool.fetch.return_value = []

        await db.get_conversation_history("wa_1")

        _, *params = pool.fetch.call_args.args
        assert params[1] == 30


# ---------------------------------------------------------------------------
# update_lead_fields
# ---------------------------------------------------------------------------


class TestUpdateLeadFields:
    async def test_returns_dict_with_valid_fields(self, pool):
        """Валидные поля → UPDATE выполнен, возвращает dict."""
        pool.fetchrow.return_value = {"phone": "wa_1", "name": "Carlos"}

        result = await db.update_lead_fields("wa_1", name="Carlos")

        assert isinstance(result, dict)
        assert result["name"] == "Carlos"

    async def test_sql_is_update_with_updated_at_and_returning(self, pool):
        """SQL: UPDATE leads SET ... updated_at = now() WHERE phone = $N RETURNING *."""
        pool.fetchrow.return_value = {"phone": "wa_1", "name": "Carlos"}

        await db.update_lead_fields("wa_1", name="Carlos")

        sql = pool.fetchrow.call_args.args[0]
        assert sql.strip().upper().startswith("UPDATE LEADS SET")
        assert "updated_at = now()" in sql
        assert "RETURNING *" in sql

    async def test_params_order_field_values_then_phone_last(self, pool):
        """Порядок параметров: значения полей ($1..$n), phone последним ($n+1)."""
        pool.fetchrow.return_value = {"phone": "wa_1", "name": "Carlos", "age": 40}

        await db.update_lead_fields("wa_1", name="Carlos", age=40)

        _, *params = pool.fetchrow.call_args.args
        # phone — последний параметр
        assert params[-1] == "wa_1"
        # значения полей идут раньше phone
        assert "Carlos" in params
        assert 40 in params
        name_idx = params.index("Carlos")
        phone_idx = params.index("wa_1")
        assert name_idx < phone_idx

    async def test_empty_fields_calls_select_not_update(self, pool):
        """Пустые поля → делегирует get_lead_by_phone (SELECT), UPDATE не выполняется."""
        pool.fetchrow.return_value = {"phone": "wa_1"}

        await db.update_lead_fields("wa_1")

        sql = pool.fetchrow.call_args.args[0]
        assert "SELECT" in sql
        assert "UPDATE" not in sql

    async def test_bad_column_raises_value_error_before_query(self, pool):
        """Неизвестная колонка → ValueError, fetchrow не вызывается вообще."""
        with pytest.raises(ValueError, match="Недопустимые колонки"):
            await db.update_lead_fields("wa_1", nonexistent_field="oops")

        pool.fetchrow.assert_not_called()

    async def test_returns_none_when_lead_not_found(self, pool):
        """fetchrow вернул None (лида нет) → результат None."""
        pool.fetchrow.return_value = None

        result = await db.update_lead_fields("wa_1", name="Ghost")

        assert result is None


# ---------------------------------------------------------------------------
# is_ready
# ---------------------------------------------------------------------------


class TestIsReady:
    def test_false_when_pool_is_none(self):
        """db._pool is None → is_ready() возвращает False."""
        original = db._pool
        db._pool = None
        try:
            assert db.is_ready() is False
        finally:
            db._pool = original

    def test_true_when_pool_is_set(self):
        """db._pool = <объект> → is_ready() возвращает True."""
        original = db._pool
        db._pool = object()  # любой не-None объект
        try:
            assert db.is_ready() is True
        finally:
            db._pool = original


# ---------------------------------------------------------------------------
# get_unprocessed_inbound
# ---------------------------------------------------------------------------


class TestGetUnprocessedInbound:
    async def test_returns_list_of_dicts(self, pool):
        """fetch вернул 2 записи → список из 2 dict."""
        pool.fetch.return_value = [
            {"id": "uuid-1", "lead_phone": "wa_1", "text": "Hola", "processed": False},
            {"id": "uuid-2", "lead_phone": "wa_1", "text": "Como estas", "processed": False},
        ]

        result = await db.get_unprocessed_inbound("wa_1")

        assert isinstance(result, list)
        assert len(result) == 2
        assert all(isinstance(r, dict) for r in result)

    async def test_empty_returns_empty_list(self, pool):
        """fetch вернул [] → пустой список (уже обработано или нет сообщений)."""
        pool.fetch.return_value = []

        result = await db.get_unprocessed_inbound("wa_1")

        assert result == []

    async def test_sql_contains_direction_inbound(self, pool):
        """SQL фильтрует direction = 'inbound'."""
        pool.fetch.return_value = []

        await db.get_unprocessed_inbound("wa_1")

        sql = pool.fetch.call_args.args[0]
        assert "direction = 'inbound'" in sql

    async def test_sql_contains_processed_false(self, pool):
        """SQL фильтрует processed = false."""
        pool.fetch.return_value = []

        await db.get_unprocessed_inbound("wa_1")

        sql = pool.fetch.call_args.args[0]
        assert "processed = false" in sql

    async def test_sql_contains_order_by_created_at_asc(self, pool):
        """SQL содержит ORDER BY created_at ASC (хронологический порядок)."""
        pool.fetch.return_value = []

        await db.get_unprocessed_inbound("wa_1")

        sql = pool.fetch.call_args.args[0]
        assert "ORDER BY created_at ASC" in sql

    async def test_phone_passed_as_param_not_in_sql_text(self, pool):
        """phone передаётся отдельным параметром $1, не вставляется в строку SQL."""
        pool.fetch.return_value = []
        phone = "wa_521234567890"

        await db.get_unprocessed_inbound(phone)

        sql, *params = pool.fetch.call_args.args
        assert phone not in sql
        assert "$1" in sql
        assert params[0] == phone


# ---------------------------------------------------------------------------
# mark_messages_processed
# ---------------------------------------------------------------------------


class TestMarkMessagesProcessed:
    async def test_empty_ids_returns_zero_without_pool(self, pool):
        """Пустой список ids → немедленный return 0, fetch НЕ вызван."""
        result = await db.mark_messages_processed([])

        assert result == 0
        pool.fetch.assert_not_called()

    async def test_non_empty_ids_returns_count(self, pool):
        """Непустой список → fetch вызван, возвращает len(результата)."""
        pool.fetch.return_value = [
            {"id": "uuid-1"},
            {"id": "uuid-2"},
        ]

        result = await db.mark_messages_processed(["uuid-1", "uuid-2"])

        assert result == 2

    async def test_sql_contains_set_processed_true(self, pool):
        """SQL содержит SET processed = true."""
        pool.fetch.return_value = [{"id": "uuid-1"}]

        await db.mark_messages_processed(["uuid-1"])

        sql = pool.fetch.call_args.args[0]
        assert "processed = true" in sql

    async def test_sql_contains_processed_at_now(self, pool):
        """SQL содержит processed_at = now()."""
        pool.fetch.return_value = [{"id": "uuid-1"}]

        await db.mark_messages_processed(["uuid-1"])

        sql = pool.fetch.call_args.args[0]
        assert "processed_at = now()" in sql

    async def test_sql_contains_any_uuid_array(self, pool):
        """SQL содержит ANY($1::uuid[]) — параметризованный массив UUID."""
        pool.fetch.return_value = [{"id": "uuid-1"}]

        await db.mark_messages_processed(["uuid-1"])

        sql = pool.fetch.call_args.args[0]
        assert "ANY($1::uuid[])" in sql

    async def test_sql_contains_returning_id(self, pool):
        """SQL содержит RETURNING id для подсчёта реально обновлённых строк."""
        pool.fetch.return_value = []

        await db.mark_messages_processed(["uuid-x"])

        sql = pool.fetch.call_args.args[0]
        assert "RETURNING id" in sql

    async def test_ids_passed_as_single_param(self, pool):
        """Список ids передаётся как единственный параметр $1."""
        ids = ["uuid-a", "uuid-b", "uuid-c"]
        pool.fetch.return_value = [{"id": i} for i in ids]

        await db.mark_messages_processed(ids)

        _, *params = pool.fetch.call_args.args
        assert params[0] == ids


# ---------------------------------------------------------------------------
# is_whitelisted
# ---------------------------------------------------------------------------


class TestIsWhitelisted:
    async def test_returns_true_when_row_found(self, pool):
        """fetchrow вернул строку → True (номер в whitelist)."""
        pool.fetchrow.return_value = {"phone": "wa_1"}

        result = await db.is_whitelisted("wa_1")

        assert result is True

    async def test_returns_false_when_not_found(self, pool):
        """fetchrow вернул None (нет в whitelist) → False."""
        pool.fetchrow.return_value = None

        result = await db.is_whitelisted("wa_1")

        assert result is False

    async def test_sql_contains_bot_whitelist(self, pool):
        """SQL обращается к таблице bot_whitelist."""
        pool.fetchrow.return_value = None

        await db.is_whitelisted("wa_1")

        sql = pool.fetchrow.call_args.args[0]
        assert "bot_whitelist" in sql

    async def test_phone_passed_as_param(self, pool):
        """phone передаётся отдельным параметром $1, не вставляется в SQL."""
        pool.fetchrow.return_value = None
        phone = "wa_521234567890"

        await db.is_whitelisted(phone)

        sql, *params = pool.fetchrow.call_args.args
        assert phone not in sql
        assert "$1" in sql
        assert params[0] == [phone]

    async def test_mexican_both_forms_checked(self, pool):
        """Запись 'wa_52…' (импорт HubSpot) должна срабатывать для входящего 'wa_521…'."""
        pool.fetchrow.return_value = None
        await db.is_whitelisted("wa_5215512345678")
        params = pool.fetchrow.call_args.args[1:]
        assert set(params[0]) == {"wa_5215512345678", "wa_525512345678"}

    async def test_garbage_phone_false_no_sql(self, pool):
        """Пустой/бесцифровой номер → False без запроса (не падает)."""
        assert await db.is_whitelisted("") is False
        assert await db.is_whitelisted("wa_") is False
        pool.fetchrow.assert_not_called()


class TestWhitelistNoAlert:
    async def test_true_for_personal_contact(self, pool):
        """reason personal_contact → тишина без алерта."""
        pool.fetch.return_value = [{"reason": "personal_contact"}]
        assert await db.whitelist_no_alert("wa_1") is True

    async def test_false_for_vip_reason(self, pool):
        """Прочий reason (VIP-клиент) → алерт остаётся."""
        pool.fetch.return_value = [{"reason": "cliente VIP"}]
        assert await db.whitelist_no_alert("wa_1") is False

    async def test_false_when_mixed_reasons(self, pool):
        """Номер в двух формах: personal_contact + VIP → алерт не глушим."""
        pool.fetch.return_value = [{"reason": "personal_contact"}, {"reason": "VIP"}]
        assert await db.whitelist_no_alert("wa_5215512345678") is False

    async def test_false_when_not_whitelisted(self, pool):
        """Нет записи → False."""
        pool.fetch.return_value = []
        assert await db.whitelist_no_alert("wa_1") is False

    async def test_false_on_db_error(self, pool):
        """Сбой БД → False (безопаснее оставить алерт, чем проглотить)."""
        pool.fetch.side_effect = RuntimeError("boom")
        assert await db.whitelist_no_alert("wa_1") is False

    async def test_sql_reads_bot_whitelist(self, pool):
        pool.fetch.return_value = []
        await db.whitelist_no_alert("wa_1")
        assert "bot_whitelist" in pool.fetch.call_args.args[0]


# ---------------------------------------------------------------------------
# block_lead — транзакционная реализация (acquire → conn.fetchval → conn.execute)
# ---------------------------------------------------------------------------


class TestBlockLead:
    """block_lead теперь транзакционный: pool.acquire() → FakeConn.
    Используем transactional_pool fixture (те же FakeConn/FakePoolWithAcquire что у TestSetFunnelStage).
    conn.execute вызывается 1 или 2 раза: [0] = UPDATE leads, [1] = INSERT funnel_events (если current != 'lost').
    """

    async def test_escort_true_sql_contains_escort_count(self, transactional_pool):
        """escort=True → UPDATE SQL содержит escort_mention_count (инкремент)."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"  # лид найден, стадия не 'lost'

        await db.block_lead("wa_1", "Ищет интим-услуги", escort=True)

        update_sql = conn.execute.call_args_list[0].args[0]
        assert "escort_mention_count" in update_sql

    async def test_escort_true_sql_contains_do_not_contact(self, transactional_pool):
        """escort=True → UPDATE SQL содержит do_not_contact = true."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"

        await db.block_lead("wa_1", "Ищет интим-услуги", escort=True)

        update_sql = conn.execute.call_args_list[0].args[0]
        assert "do_not_contact = true" in update_sql

    async def test_escort_true_sql_contains_100_years(self, transactional_pool):
        """escort=True → UPDATE SQL содержит interval '100 years' (блок навсегда)."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"

        await db.block_lead("wa_1", "Ищет интим-услуги", escort=True)

        update_sql = conn.execute.call_args_list[0].args[0]
        assert "interval '100 years'" in update_sql

    async def test_escort_true_sql_contains_lost_and_null(self, transactional_pool):
        """escort=True → UPDATE SQL содержит funnel_stage = 'lost' и next_followup_at = NULL."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"

        await db.block_lead("wa_1", "Ищет интим-услуги", escort=True)

        update_sql = conn.execute.call_args_list[0].args[0]
        assert "funnel_stage = 'lost'" in update_sql
        assert "next_followup_at = NULL" in update_sql

    async def test_escort_true_inserts_funnel_event(self, transactional_pool):
        """current != 'lost' + escort=True → второй execute INSERT в funnel_events с to_stage 'lost'."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"

        await db.block_lead("wa_1", "Ищет интим-услуги", escort=True)

        all_sql = [call.args[0] for call in conn.execute.call_args_list]
        assert any("funnel_events" in sql for sql in all_sql), (
            f"INSERT в funnel_events не найден, вызовы execute: {all_sql}"
        )
        funnel_sql = next(sql for sql in all_sql if "funnel_events" in sql)
        assert "'lost'" in funnel_sql

    async def test_escort_false_no_escort_count(self, transactional_pool):
        """escort=False → UPDATE SQL НЕ содержит escort_mention_count."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"

        await db.block_lead("wa_1", "Агрессия", escort=False)

        update_sql = conn.execute.call_args_list[0].args[0]
        assert "escort_mention_count" not in update_sql

    async def test_escort_false_still_blocks(self, transactional_pool):
        """escort=False → do_not_contact + manual_until 100 лет — блок всё равно ставится."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"

        await db.block_lead("wa_1", "Агрессия", escort=False)

        update_sql = conn.execute.call_args_list[0].args[0]
        assert "do_not_contact = true" in update_sql
        assert "interval '100 years'" in update_sql

    async def test_not_found_returns_without_execute(self, transactional_pool):
        """fetchval вернул None (лид не найден) → ранний return, conn.execute НЕ вызван."""
        conn = transactional_pool
        conn.fetchval.return_value = None  # лид не найден

        await db.block_lead("wa_missing", "test reason", escort=False)

        conn.execute.assert_not_called()

    async def test_already_lost_no_funnel_event(self, transactional_pool):
        """current='lost' → UPDATE выполняется, но INSERT в funnel_events НЕ вызывается."""
        conn = transactional_pool
        conn.fetchval.return_value = "lost"  # уже заблокирован

        await db.block_lead("wa_1", "Агрессия", escort=False)

        # UPDATE должен быть вызван ровно один раз
        assert conn.execute.call_count == 1, (
            f"Ожидали ровно 1 execute (UPDATE), получили {conn.execute.call_count}"
        )
        # И это не INSERT в funnel_events
        only_sql = conn.execute.call_args_list[0].args[0]
        assert "funnel_events" not in only_sql, (
            "INSERT в funnel_events не ожидался (current='lost' уже), SQL: {only_sql}"
        )

    async def test_phone_and_reason_passed_as_params(self, transactional_pool):
        """phone и reason передаются параметрами ($1,$2), не вставляются в SQL-строку."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"
        phone = "wa_555"
        reason = "тест"

        await db.block_lead(phone, reason, escort=False)

        # Первый execute — UPDATE leads SET ... WHERE phone = $1
        update_call = conn.execute.call_args_list[0]
        sql, *params = update_call.args
        assert phone not in sql
        assert phone in params
        assert reason in params


# ---------------------------------------------------------------------------
# touch_last_inbound
# ---------------------------------------------------------------------------


class TestTouchLastInbound:
    async def test_sql_contains_last_inbound_at_now(self, pool):
        """SQL обновляет last_inbound_at = now()."""
        await db.touch_last_inbound("wa_1")

        sql = pool.execute.call_args.args[0]
        assert "last_inbound_at = now()" in sql

    async def test_sql_contains_phone_param(self, pool):
        """phone передаётся параметром $1."""
        phone = "wa_999"

        await db.touch_last_inbound(phone)

        sql, *params = pool.execute.call_args.args
        assert phone not in sql
        assert params[0] == phone


# ---------------------------------------------------------------------------
# set_funnel_stage — транзакционный мок
# ---------------------------------------------------------------------------


class _FakeAsyncCtxManager:
    """Async context manager-заглушка для мокинга acquire() и transaction()."""

    def __init__(self, value=None):
        self._value = value

    async def __aenter__(self):
        return self._value

    async def __aexit__(self, *args):
        pass


class FakeConn:
    """Заглушка asyncpg.Connection: fetchval + execute."""

    def __init__(self):
        self.fetchval = AsyncMock()
        self.execute = AsyncMock()

    def transaction(self):
        return _FakeAsyncCtxManager(None)


class FakePoolWithAcquire:
    """Заглушка pool с acquire() → async ctx → FakeConn."""

    def __init__(self, conn: "FakeConn"):
        self._conn = conn

    def acquire(self):
        return _FakeAsyncCtxManager(self._conn)


@pytest.fixture()
def transactional_pool():
    """Подменить db._pool на FakePoolWithAcquire, вернуть FakeConn для проверок."""
    conn = FakeConn()
    fake_pool = FakePoolWithAcquire(conn)
    original = db._pool
    db._pool = fake_pool
    yield conn
    db._pool = original


class TestSetFunnelStage:
    async def test_unknown_stage_raises_value_error(self):
        """to_stage не в FUNNEL_STAGES → ValueError до обращения к пулу."""
        with pytest.raises(ValueError, match="bogus"):
            await db.set_funnel_stage("wa_1", "bogus")

    async def test_same_stage_returns_false_no_execute(self, transactional_pool):
        """current == to_stage → возвращает False и НЕ вызывает ни одного execute."""
        conn = transactional_pool
        conn.fetchval.return_value = "qualified"  # текущая стадия = то, что хотим

        result = await db.set_funnel_stage("wa_1", "qualified")

        assert result is False
        conn.execute.assert_not_called()

    async def test_stage_change_returns_true_and_inserts_funnel_event(self, transactional_pool):
        """Реальная смена стадии → возвращает True, один из execute содержит 'funnel_events'."""
        conn = transactional_pool
        conn.fetchval.return_value = "new"  # было "new", будет "qualifying"

        result = await db.set_funnel_stage("wa_1", "qualifying")

        assert result is True
        all_sql = [call.args[0] for call in conn.execute.call_args_list]
        assert any("funnel_events" in sql for sql in all_sql), (
            f"INSERT в funnel_events не найден среди вызовов execute: {all_sql}"
        )

    async def test_lost_stage_sets_next_followup_null(self, transactional_pool):
        """Стадия 'lost' (NO_FOLLOWUP) → SQL UPDATE содержит 'next_followup_at = NULL'."""
        conn = transactional_pool
        conn.fetchval.return_value = "pitched"

        await db.set_funnel_stage("wa_1", "lost")

        all_sql = [call.args[0] for call in conn.execute.call_args_list]
        assert any("next_followup_at = NULL" in sql for sql in all_sql), (
            f"Ожидали next_followup_at = NULL, SQL-вызовы: {all_sql}"
        )

    async def test_qualified_stage_uses_make_interval(self, transactional_pool):
        """Стадия 'qualified' (FOLLOWUP_FIRST_DELAY_HOURS=48) → SQL содержит 'make_interval'."""
        conn = transactional_pool
        conn.fetchval.return_value = "photo_pending"

        await db.set_funnel_stage("wa_1", "qualified")

        all_sql = [call.args[0] for call in conn.execute.call_args_list]
        assert any("make_interval" in sql for sql in all_sql), (
            f"Ожидали make_interval в SQL для qualified, вызовы: {all_sql}"
        )


class TestSearchScenariosByVector:
    """RAG-запрос по эмбеддингу: cosine, исключение scheduled, top_k."""

    async def test_sql_excludes_scheduled_and_uses_cosine(self, pool):
        pool.fetch.return_value = [{"id": 1, "template_es": "x", "mode": "bot_auto",
                                    "ai_allowed": True, "blocks_lead": False, "score": 0.7}]
        res = await db.search_scenarios_by_vector("[0.1,0.2]", top_k=3)
        sql, *params = pool.fetch.call_args.args
        # служебные исключены
        assert "trigger_type IS DISTINCT FROM 'scheduled'" in sql
        # косинус + только активные с эмбеддингом
        assert "embedding <=> $1::vector" in sql
        assert "is_active = true" in sql
        assert "embedding IS NOT NULL" in sql
        # параметры: вектор $1, top_k $2
        assert params[0] == "[0.1,0.2]"
        assert params[1] == 3
        assert isinstance(res, list) and res[0]["id"] == 1

    async def test_returns_list_of_dicts(self, pool):
        pool.fetch.return_value = []
        res = await db.search_scenarios_by_vector("[0.1]")
        assert res == []


# ---------------------------------------------------------------------------
# save_photo
# ---------------------------------------------------------------------------


class TestSavePhoto:
    """save_photo транзакционный: FOR UPDATE лида → EXISTS is_primary → INSERT.
    INSERT — последний conn.execute; is_primary = not has_primary (fetchval)."""

    def _insert_call(self, conn):
        """Аргументы INSERT-вызова (последний execute; первый — SELECT ... FOR UPDATE)."""
        return conn.execute.call_args_list[-1].args

    async def test_sql_contains_required_keywords(self, transactional_pool):
        conn = transactional_pool
        conn.fetchval.return_value = False  # ещё нет primary
        await db.save_photo("wa_1", "https://url", "wa_1/abc.jpg", "ok")

        sql = self._insert_call(conn)[0]
        for keyword in ("lead_photos", "vision_analyzed", "vision_verdict", "is_primary"):
            assert keyword in sql, f"Keyword '{keyword}' не найден в SQL"
        # FOR UPDATE на лида — в первом execute
        assert "FOR UPDATE" in conn.execute.call_args_list[0].args[0]

    async def test_param_order(self, transactional_pool):
        conn = transactional_pool
        conn.fetchval.return_value = False
        await db.save_photo(
            "wa_phone", "https://storage_url", "wa_phone/abc.jpg", "ok",
            analysis={"detail": "fine"}, reasons=["clear face"], channel="whatsapp",
        )
        args = self._insert_call(conn)
        assert args[1] == "wa_phone"
        assert args[2] == "whatsapp"
        assert args[3] == "https://storage_url"
        assert args[4] == "wa_phone/abc.jpg"
        assert args[5] == {"detail": "fine"}
        assert args[6] == "ok"
        assert args[7] == ["clear face"]
        assert args[8] is True  # is_primary = not has_primary(False)

    async def test_is_primary_false_when_already_has_primary(self, transactional_pool):
        conn = transactional_pool
        conn.fetchval.return_value = True  # у лида уже есть primary
        await db.save_photo("wa_1", None, None, "ok")
        assert self._insert_call(conn)[8] is False

    async def test_analysis_none_defaults_to_empty_dict(self, transactional_pool):
        conn = transactional_pool
        conn.fetchval.return_value = False
        await db.save_photo("wa_1", None, None, "manual", analysis=None)
        assert self._insert_call(conn)[5] == {}

    async def test_reasons_none_defaults_to_empty_list(self, transactional_pool):
        conn = transactional_pool
        conn.fetchval.return_value = False
        await db.save_photo("wa_1", None, None, "manual", reasons=None)
        assert self._insert_call(conn)[7] == []

    async def test_db_error_raises(self, transactional_pool):
        conn = transactional_pool
        conn.execute.side_effect = RuntimeError("db down")
        with pytest.raises(RuntimeError, match="db down"):
            await db.save_photo("wa_1", None, None, "ok")


# ---------------------------------------------------------------------------
# mark_photo_received
# ---------------------------------------------------------------------------


class TestMarkPhotoReceived:

    async def test_sql_contains_update_leads_photo_received(self, pool):
        """SQL содержит UPDATE leads SET photo_received."""
        await db.mark_photo_received("wa_1", True)

        sql = pool.execute.call_args.args[0]
        assert "UPDATE leads" in sql
        assert "photo_received" in sql

    async def test_params_phone_and_received_bool(self, pool):
        """Параметры: args[1]=phone, args[2]=received (bool)."""
        await db.mark_photo_received("wa_9999", False)

        args = pool.execute.call_args.args
        assert args[1] == "wa_9999", f"$1 phone: {args[1]}"
        assert args[2] is False,     f"$2 received: {args[2]}"

    async def test_db_error_raises(self, pool):
        """Ошибка пула → пробрасывается наружу."""
        pool.execute.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError, match="db down"):
            await db.mark_photo_received("wa_1", True)


# ---------------------------------------------------------------------------
# count_recent_photos
# ---------------------------------------------------------------------------


class TestCountRecentPhotos:

    async def test_sql_contains_lead_photos_and_make_interval(self, pool):
        """SQL содержит lead_photos и make_interval."""
        pool.fetchval.return_value = 0

        await db.count_recent_photos("wa_1")

        sql = pool.fetchval.call_args.args[0]
        assert "lead_photos" in sql,    "lead_photos не найден в SQL"
        assert "make_interval" in sql,  "make_interval не найден в SQL"

    async def test_returns_fetchval_result(self, pool):
        """Возвращает именно то, что вернул fetchval (счётчик)."""
        pool.fetchval.return_value = 3

        result = await db.count_recent_photos("wa_1", hours=2)

        assert result == 3

    async def test_default_hours_is_one(self, pool):
        """По умолчанию hours=1 (второй параметр SQL)."""
        pool.fetchval.return_value = 0

        await db.count_recent_photos("wa_1")

        _, *params = pool.fetchval.call_args.args
        assert params[0] == "wa_1"
        assert params[1] == 1, f"Ожидали hours=1 по умолчанию, получили {params[1]}"

    async def test_custom_hours_passed_as_param(self, pool):
        """Кастомный hours передаётся вторым SQL-параметром."""
        pool.fetchval.return_value = 0

        await db.count_recent_photos("wa_1", hours=6)

        _, *params = pool.fetchval.call_args.args
        assert params[1] == 6, f"Ожидали hours=6, получили {params[1]}"


# ---------------------------------------------------------------------------
# get_scenario_template
# ---------------------------------------------------------------------------


class TestGetScenarioTemplate:
    """get_scenario_template: int id → SELECT template_es; не-int → None без запроса; ошибка → None."""

    async def test_int_id_returns_fetchval_result(self, pool):
        """int id → fetchval вызван, возвращает значение template_es (строку)."""
        pool.fetchval.return_value = "Hola, por favor envía otra foto"

        result = await db.get_scenario_template(5)

        assert result == "Hola, por favor envía otra foto"
        pool.fetchval.assert_awaited_once()

    async def test_sql_contains_template_es(self, pool):
        """SQL содержит 'template_es' — правильная колонка (не title, не template_en)."""
        pool.fetchval.return_value = "template text"

        await db.get_scenario_template(5)

        sql = pool.fetchval.call_args.args[0]
        assert "template_es" in sql, f"'template_es' не найден в SQL: {sql!r}"

    async def test_none_id_returns_none_without_query(self, pool):
        """id=None (не int) → немедленно None, fetchval НЕ вызван."""
        result = await db.get_scenario_template(None)

        assert result is None
        pool.fetchval.assert_not_called()

    async def test_string_id_returns_none_without_query(self, pool):
        """Строковый id → немедленно None, fetchval НЕ вызван."""
        result = await db.get_scenario_template("5")

        assert result is None
        pool.fetchval.assert_not_called()

    async def test_db_error_returns_none_no_raise(self, pool):
        """Ошибка БД → возвращает None (не пробрасывает), соответствуя поведению get_scenario_title."""
        pool.fetchval.side_effect = RuntimeError("db error")

        result = await db.get_scenario_template(5)

        assert result is None


# ---------------------------------------------------------------------------
# add_to_whitelist / remove_from_whitelist (блок 10)
# ---------------------------------------------------------------------------


class TestAddToWhitelist:
    @pytest.fixture(autouse=True)
    def _no_existing(self, pool):
        """По умолчанию номера ещё нет в whitelist ни в какой форме."""
        pool.fetchval.return_value = None

    async def test_inserts_into_bot_whitelist(self, pool):
        """SQL — INSERT в bot_whitelist с ON CONFLICT (повторное добавление не падает)."""
        await db.add_to_whitelist("wa_521234567890", "VIP-клиент", "anna")

        sql = pool.execute.call_args.args[0]
        assert "INSERT INTO bot_whitelist" in sql
        assert "ON CONFLICT" in sql

    async def test_phone_normalized_to_wa_digits(self, pool):
        """Мексика 52 + 10 цифр → канон 'wa_521…' (формат Wazzup)."""
        await db.add_to_whitelist("+52 55 1234-5678", "VIP", "anna")

        params = pool.execute.call_args.args[1:]
        assert params[0] == "wa_5215512345678"

    async def test_existing_other_form_updated_not_paired(self, pool):
        """Номер уже лежит как 'wa_52…' → обновляем ТУ запись, пару 'wa_521…' не создаём."""
        pool.fetchval.return_value = "wa_525512345678"
        await db.add_to_whitelist("wa_5215512345678", "personal_contact", "x")
        params = pool.execute.call_args.args[1:]
        assert params[0] == "wa_525512345678"

    async def test_already_wa_prefixed_stays_same(self, pool):
        """Вход уже 'wa_...' → не задваивается префикс."""
        await db.add_to_whitelist("wa_521234567890", "VIP", "anna")

        params = pool.execute.call_args.args[1:]
        assert params[0] == "wa_521234567890"

    async def test_reason_and_added_by_passed_as_params(self, pool):
        """reason/added_by идут параметрами $2/$3, не в SQL."""
        await db.add_to_whitelist("wa_1", "клиент агентства", "anna")

        params = pool.execute.call_args.args[1:]
        assert params == ("wa_1", "клиент агентства", "anna")

    async def test_db_error_raises(self, pool):
        """Ошибка БД пробрасывается (в отличие от get_scenario_*)."""
        pool.execute.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            await db.add_to_whitelist("wa_1", "VIP", "anna")

    async def test_empty_phone_raises_no_sql(self, pool):
        """Пустой/бесцифровой телефон → ValueError, SQL не выполняется."""
        with pytest.raises(ValueError):
            await db.add_to_whitelist("", "VIP", "anna")
        pool.execute.assert_not_called()

    async def test_none_phone_raises_no_sql(self, pool):
        with pytest.raises(ValueError):
            await db.add_to_whitelist(None, "VIP", "anna")  # type: ignore[arg-type]
        pool.execute.assert_not_called()


class TestRemoveFromWhitelist:
    async def test_deletes_from_bot_whitelist(self, pool):
        """SQL — DELETE из bot_whitelist по phone."""
        await db.remove_from_whitelist("wa_521234567890")

        sql = pool.execute.call_args.args[0]
        assert "DELETE FROM bot_whitelist" in sql

    async def test_phone_normalized(self, pool):
        """Удаляются обе формы мексиканского номера (иначе пара продолжит глушить бота)."""
        await db.remove_from_whitelist("+52 55 1234-5678")

        params = pool.execute.call_args.args[1:]
        assert set(params[0]) == {"wa_5215512345678", "wa_525512345678"}

    async def test_phone_passed_as_param(self, pool):
        """phone параметром $1, не в SQL."""
        await db.remove_from_whitelist("wa_1")

        sql, *params = pool.execute.call_args.args
        assert "wa_1" not in sql
        assert params[0] == ["wa_1"]

    async def test_db_error_raises(self, pool):
        pool.execute.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            await db.remove_from_whitelist("wa_1")

    async def test_empty_phone_raises_no_sql(self, pool):
        """Пустой телефон → ValueError, DELETE не выполняется."""
        with pytest.raises(ValueError):
            await db.remove_from_whitelist("")
        pool.execute.assert_not_called()

    async def test_delete_zero_logs_warning(self, pool, caplog):
        """execute вернул 'DELETE 0' (не было записи) → предупреждение, не 'удалён'."""
        import logging
        pool.execute.return_value = "DELETE 0"
        with caplog.at_level(logging.WARNING, logger="matchmatch.db"):
            await db.remove_from_whitelist("wa_1")
        assert any("не найден при удалении" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# Тестовые bypass-номера (мини-CRM, 2026-08-19)
# ---------------------------------------------------------------------------

class TestTestBypassPhones:
    async def test_get_empty_when_no_setting(self, pool):
        pool.fetchval.return_value = None
        assert await db.get_test_bypass_phones() == []

    async def test_get_parses_json(self, pool):
        pool.fetchval.return_value = '[{"phone": "wa_1", "label": "Мила"}]'
        assert await db.get_test_bypass_phones() == [{"phone": "wa_1", "label": "Мила"}]

    async def test_get_db_error_returns_empty(self, pool):
        """Сбой БД → [] (безопасный дефолт, не роняем main.py)."""
        pool.fetchval.side_effect = RuntimeError("db down")
        assert await db.get_test_bypass_phones() == []

    async def test_add_normalizes_phone_and_upserts(self, pool):
        pool.fetchval.return_value = None  # изначально пусто
        items = await db.add_test_bypass_phone("+7 963 570-88-80", "Мила")
        assert items == [{"phone": "wa_79635708880", "label": "Мила"}]
        # записали именно этот JSON в app_settings
        sql, *params = pool.execute.call_args.args
        assert "test_bypass_phones" in params

    async def test_add_replaces_existing_same_phone(self, pool):
        """Повторное добавление того же номера — апсерт (обновляет label), не дублирует."""
        pool.fetchval.return_value = '[{"phone": "wa_1", "label": "Старое имя"}]'
        items = await db.add_test_bypass_phone("wa_1", "Новое имя")
        assert items == [{"phone": "wa_1", "label": "Новое имя"}]

    async def test_remove_filters_out_phone(self, pool):
        pool.fetchval.return_value = ('[{"phone": "wa_1", "label": "A"}, '
                                      '{"phone": "wa_2", "label": "B"}]')
        items = await db.remove_test_bypass_phone("wa_1")
        assert items == [{"phone": "wa_2", "label": "B"}]


class TestResetLeadHistory:
    async def test_deletes_from_leads_by_phone(self, pool):
        pool.execute.return_value = "DELETE 1"
        result = await db.reset_lead_history("wa_79635708880")
        assert result is True
        sql, *params = pool.execute.call_args.args
        assert "DELETE FROM leads" in sql
        assert params[0] == "wa_79635708880"

    async def test_phone_normalized(self, pool):
        pool.execute.return_value = "DELETE 1"
        await db.reset_lead_history("+7 963 570-88-80")
        params = pool.execute.call_args.args[1:]
        assert params[0] == "wa_79635708880"

    async def test_no_existing_lead_returns_false_not_error(self, pool):
        """Номер и так уже 'чистый' (не было лида) — не ошибка, просто False."""
        pool.execute.return_value = "DELETE 0"
        assert await db.reset_lead_history("wa_1") is False

    async def test_db_error_raises(self, pool):
        pool.execute.side_effect = RuntimeError("db down")
        with pytest.raises(RuntimeError):
            await db.reset_lead_history("wa_1")


# ---------------------------------------------------------------------------
# set_manual / set_auto / list_active_leads / list_whitelist (блок 11)
# ---------------------------------------------------------------------------


class TestSetManual:
    async def test_returns_true_when_found(self, pool):
        pool.fetchrow.return_value = {"phone": "wa_1"}
        assert await db.set_manual("wa_1") is True

    async def test_returns_false_when_not_found(self, pool):
        pool.fetchrow.return_value = None
        assert await db.set_manual("wa_1") is False

    async def test_sql_sets_manual_and_nulls_until(self, pool):
        pool.fetchrow.return_value = {"phone": "wa_1"}
        await db.set_manual("wa_1")
        sql = pool.fetchrow.call_args.args[0]
        assert "mode = 'manual'" in sql
        assert "manual_until = NULL" in sql

    async def test_error_raises(self, pool):
        pool.fetchrow.side_effect = RuntimeError("db")
        with pytest.raises(RuntimeError):
            await db.set_manual("wa_1")


class TestSetAuto:
    async def test_returns_true_when_found(self, pool):
        pool.fetchrow.return_value = {"phone": "wa_1"}
        assert await db.set_auto("wa_1") is True

    async def test_returns_false_when_not_found(self, pool):
        pool.fetchrow.return_value = None
        assert await db.set_auto("wa_1") is False

    async def test_sql_sets_auto(self, pool):
        pool.fetchrow.return_value = {"phone": "wa_1"}
        await db.set_auto("wa_1")
        sql = pool.fetchrow.call_args.args[0]
        assert "mode = 'auto'" in sql

    async def test_sql_does_not_clear_do_not_contact(self, pool):
        """set_auto НЕ трогает do_not_contact — контр-действие к block_lead это
        resume_lead, не set_auto (регресс: кнопка «Вернуть боту» в manager_bot.py
        должна звать resume_lead, а не set_auto — иначе заблокированный лид
        остаётся молчащим даже после «возврата боту»)."""
        pool.fetchrow.return_value = {"phone": "wa_1"}
        await db.set_auto("wa_1")
        sql = pool.fetchrow.call_args.args[0]
        assert "do_not_contact" not in sql


class TestResumeLead:
    """Контр-действие к block_lead (кнопка «Вернуть боту») — ДОЛЖНА снимать
    do_not_contact, иначе заблокированный лид остаётся молчащим (см. manager_bot.py
    _cb_release/_cmd_release)."""

    async def test_returns_true_when_found(self, pool):
        pool.fetchrow.return_value = {"phone": "wa_1"}
        assert await db.resume_lead("wa_1") is True

    async def test_returns_false_when_not_found(self, pool):
        pool.fetchrow.return_value = None
        assert await db.resume_lead("wa_1") is False

    async def test_sql_clears_do_not_contact_and_sets_auto(self, pool):
        pool.fetchrow.return_value = {"phone": "wa_1"}
        await db.resume_lead("wa_1")
        sql = pool.fetchrow.call_args.args[0]
        assert "do_not_contact = false" in sql
        assert "mode = 'auto'" in sql


class TestListActiveLeads:
    async def test_no_stage_uses_active_stages_array(self, pool):
        pool.fetch.return_value = []
        await db.list_active_leads()
        sql, *params = pool.fetch.call_args.args
        assert "funnel_stage = ANY" in sql
        # первый параметр — список активных стадий
        assert isinstance(params[0], list)
        assert "new" in params[0]

    async def test_with_stage_filters(self, pool):
        pool.fetch.return_value = []
        await db.list_active_leads(stage="qualifying")
        sql, *params = pool.fetch.call_args.args
        assert "funnel_stage = $1" in sql
        assert params[0] == "qualifying"

    async def test_limit_passed(self, pool):
        pool.fetch.return_value = []
        await db.list_active_leads(limit=5)
        params = pool.fetch.call_args.args[1:]
        assert 5 in params

    async def test_returns_dicts(self, pool):
        pool.fetch.return_value = [{"phone": "wa_1"}]
        out = await db.list_active_leads()
        assert out == [{"phone": "wa_1"}]


class TestListWhitelist:
    async def test_queries_bot_whitelist(self, pool):
        pool.fetch.return_value = []
        await db.list_whitelist()
        sql = pool.fetch.call_args.args[0]
        assert "FROM bot_whitelist" in sql

    async def test_returns_dicts(self, pool):
        pool.fetch.return_value = [{"phone": "wa_1", "reason": "VIP"}]
        out = await db.list_whitelist()
        assert out[0]["reason"] == "VIP"


# ---------------------------------------------------------------------------
# get_lead_photos (блок 11 — фото в карточке)
# ---------------------------------------------------------------------------


class TestGetLeadPhotos:
    async def test_queries_lead_photos_with_url_filter(self, pool):
        pool.fetch.return_value = []
        await db.get_lead_photos("wa_1")
        sql, *params = pool.fetch.call_args.args
        assert "FROM lead_photos" in sql
        assert "storage_url IS NOT NULL" in sql
        assert params[0] == "wa_1"

    async def test_returns_dicts(self, pool):
        pool.fetch.return_value = [{"storage_url": "https://x/1.jpg", "vision_verdict": "ok"}]
        out = await db.get_lead_photos("wa_1")
        assert out[0]["storage_url"] == "https://x/1.jpg"

    async def test_error_raises(self, pool):
        pool.fetch.side_effect = RuntimeError("db")
        with pytest.raises(RuntimeError):
            await db.get_lead_photos("wa_1")


# ---------------------------------------------------------------------------
# phones_with_unprocessed_inbound (блок 12 — startup-sweep)
# ---------------------------------------------------------------------------


class TestPhonesWithUnprocessedInbound:
    async def test_returns_phone_list(self, pool):
        pool.fetch.return_value = [{"lead_phone": "wa_1"}, {"lead_phone": "wa_2"}]
        out = await db.phones_with_unprocessed_inbound()
        assert out == ["wa_1", "wa_2"]

    async def test_sql_filters_unprocessed_inbound(self, pool):
        pool.fetch.return_value = []
        await db.phones_with_unprocessed_inbound()
        sql = pool.fetch.call_args.args[0]
        assert "DISTINCT lead_phone" in sql
        assert "processed = false" in sql
        assert "inbound" in sql

    async def test_error_raises(self, pool):
        pool.fetch.side_effect = RuntimeError("db")
        with pytest.raises(RuntimeError):
            await db.phones_with_unprocessed_inbound()


# ---------------------------------------------------------------------------
# Блок 13: app_settings / due_followups / event-функции
# ---------------------------------------------------------------------------


class TestSettings:
    async def test_get_setting(self, pool):
        pool.fetchval.return_value = "2026-08-15"
        assert await db.get_setting("event_date") == "2026-08-15"

    async def test_get_settings_bulk(self, pool):
        pool.fetch.return_value = [{"key": "event_active", "value": "1"},
                                   {"key": "event_date", "value": "2026-08-15"}]
        out = await db.get_settings(["event_active", "event_date"])
        assert out == {"event_active": "1", "event_date": "2026-08-15"}

    async def test_set_setting_upsert(self, pool):
        await db.set_setting("event_active", "1")
        sql = pool.execute.call_args.args[0]
        assert "INSERT INTO app_settings" in sql and "ON CONFLICT" in sql
        assert pool.execute.call_args.args[1:] == ("event_active", "1")


class TestDueFollowups:
    async def test_filters_in_sql(self, pool):
        pool.fetch.return_value = []
        await db.due_followups(["lost", "rejected"], 3, 24, limit=50)
        sql, *params = pool.fetch.call_args.args
        assert "next_followup_at <= now()" in sql
        assert "mode = 'auto'" in sql
        assert "do_not_contact" in sql
        assert "w.phone IS NULL" in sql          # исключение whitelist
        # страховка: не слать активному лиду (last_inbound_at свежее тихого окна)
        assert "last_inbound_at" in sql
        assert "make_interval(days => $5)" in sql  # защита от залпа: давние молчуны не догоняются
        assert "interval '20 hours'" in sql        # за 20 часов лиду уже писали — не догоняем (2026-12-11)
        assert params == [["lost", "rejected"], 3, 24, 50, 21, False]

    async def test_returns_dicts(self, pool):
        pool.fetch.return_value = [{"phone": "wa_1", "funnel_stage": "qualified",
                                    "followup_sent_count": 0, "whatsapp_name": "X", "name": None}]
        out = await db.due_followups(["lost"], 3, 24)
        assert out[0]["phone"] == "wa_1"


class TestMarkFollowupSent:
    async def test_increments_and_sets_next(self, pool):
        await db.mark_followup_sent("wa_1", None)
        sql, *params = pool.execute.call_args.args
        assert "followup_sent_count = COALESCE(followup_sent_count, 0) + 1" in sql
        assert params == ["wa_1", None]


class TestEventRecipients:
    async def test_sql_filters(self, pool):
        pool.fetch.return_value = []
        await db.event_recipients(["lost", "rejected"], "remind_1d", "2026-08-15", limit=30)
        sql, *params = pool.fetch.call_args.args
        assert "selected_service = 'event'" in sql
        assert "l.mode = 'auto'" in sql       # не пишем тем, кого ведут вручную
        assert "w.phone IS NULL" in sql
        assert "LIMIT" in sql
        assert "ORDER BY" in sql              # детерминированный порядок между тиками
        assert "NOT EXISTS" in sql            # дедуп уже отправленных — в самом SQL
        assert "<> ALL($5" in sql             # тестовые/bypass-номера исключены (по канону)
        assert params == [["lost", "rejected"], "remind_1d", "2026-08-15", 30, [], False, None]

    async def test_only_paid_filter(self, pool):
        """only_paid (check-in после ивента) → только с билетом на этот ивент / клиенты (2026-12-11)."""
        pool.fetch.return_value = []
        await db.event_recipients([], "checkin_morning", "2026-10-14", only_paid=True)
        sql, *params = pool.fetch.call_args.args
        assert "NOT $6::boolean OR" in sql
        assert params[5] is True

    async def test_exclude_phones_passed_through(self, pool):
        """Тестовые номера (bypass) не должны попадать в реальную рассылку."""
        pool.fetch.return_value = []
        await db.event_recipients([], "remind_day", "2026-08-15", limit=10,
                                  exclude_phones=frozenset({"wa_1", "wa_2"}))
        params = pool.fetch.call_args.args[1:]
        assert sorted(params[4]) == ["wa_1", "wa_2"]

    async def test_dedup_and_order_present(self, pool):
        """Регресс 2026-08-06: без ORDER BY+NOT EXISTS LIMIT возвращал одни и те же
        строки на каждом тике, если все уже получили это напоминание — рассылка
        застревала на первых N лидах, остальные не получали ничего никогда."""
        pool.fetch.return_value = []
        await db.event_recipients([], "remind_day", "2026-08-15", limit=10)
        sql = pool.fetch.call_args.args[0]
        assert "e.event_type = $2" in sql
        assert "e.meta->>'event_date' = $3" in sql


class TestEventReminderIdempotency:
    async def test_sent_true(self, pool):
        pool.fetchrow.return_value = {"?column?": 1}
        assert await db.event_reminder_sent("wa_1", "remind_1d", "2026-08-15") is True

    async def test_sent_false(self, pool):
        pool.fetchrow.return_value = None
        assert await db.event_reminder_sent("wa_1", "remind_1d", "2026-08-15") is False

    async def test_log_inserts_marker(self, pool):
        await db.log_event_reminder("wa_1", "remind_day", "2026-08-15")
        sql, *params = pool.execute.call_args.args
        assert "INSERT INTO events" in sql
        assert params == ["wa_1", "remind_day", "2026-08-15"]


class TestArmFollowupIfMissing:
    async def test_sql_guards_null_and_sets_interval(self, pool):
        await db.arm_followup_if_missing("wa_1", 48)
        sql, *params = pool.execute.call_args.args
        assert "next_followup_at IS NULL" in sql          # не перетираем существующий таймер
        assert "make_interval(hours =>" in sql
        assert "followup_sent_count = 0" in sql
        assert params == ["wa_1", 48]


class TestResetFollowupTimer:
    async def test_resets_unconditionally(self, pool):
        await db.reset_followup_timer("wa_1", 48)
        sql, *params = pool.execute.call_args.args
        assert "next_followup_at = now() + make_interval(hours =>" in sql
        assert "next_followup_at IS NULL" not in sql       # ставит ВСЕГДА, без guard
        assert "followup_sent_count = 0" in sql
        assert params == ["wa_1", 48]


class TestDailyCounter:
    async def test_incr_reads_and_writes_dated_key(self, pool):
        pool.fetchval.return_value = "5"                   # get_setting → 5
        new = await db.incr_daily_counter("cold_followups")
        assert new == 6
        # ключ по дате, значение записано
        key, val = pool.execute.call_args.args[1], pool.execute.call_args.args[2]
        assert key.startswith("counter:cold_followups:") and val == "6"

    async def test_get_counter_zero_when_absent(self, pool):
        pool.fetchval.return_value = None
        assert await db.get_daily_counter("cold_followups") == 0


class TestEventMediaPool:
    async def test_random_media_filters_by_type_primary_first(self, pool):
        """Выборка по типу: ОСНОВНОЕ (is_primary) первым, затем случайно, только активные."""
        pool.fetch.return_value = [{"storage_url": "u", "media_type": "video"}]
        await db.random_event_media("video", 1)
        sql, *params = pool.fetch.call_args.args
        assert "is_active = true" in sql and "media_type = $1" in sql
        assert "ORDER BY is_primary DESC, random()" in sql   # explainer детерминированно
        assert params == ["video", 1]

    async def test_media_sent_checks_typed_marker(self, pool):
        pool.fetchrow.return_value = {"?column?": 1}
        assert await db.event_media_sent("wa_1", "video") is True
        sql, *params = pool.fetchrow.call_args.args
        assert "direction = 'outbound'" in sql and "text = $2" in sql
        assert params == ["wa_1", db.MEDIA_MARKERS["video"]]   # типовой маркер видео

    async def test_media_sent_unknown_type_false(self, pool):
        assert await db.event_media_sent("wa_1", "gif") is False
        pool.fetchrow.assert_not_called()


# ---------------------------------------------------------------------------
# _leads_where / list_leads_page / list_leads_for_export — exclude_clients
# ---------------------------------------------------------------------------


class TestLeadsWhereExcludeClients:
    def test_exclude_clients_true_adds_not_exists(self):
        where_sql, args = db._leads_where(None, None, None, None, None, exclude_clients=True)
        assert "NOT EXISTS" in where_sql and "bot_whitelist" in where_sql
        assert args == []

    def test_exclude_clients_false_by_default(self):
        where_sql, args = db._leads_where(None, None, None, None, None)
        assert "bot_whitelist" not in where_sql
        # 2026-11-29: рабочие списки — без тестовых и архива WhatsApp
        assert where_sql == f"WHERE {db.sql_trabajo()}"


class TestListLeadsPageExcludesClients:
    async def test_query_excludes_whitelisted(self, pool):
        """Список лидов (CRM) не должен показывать whitelisted-номера — у них свой экран."""
        pool.fetch.return_value = []
        pool.fetchval.return_value = 0
        await db.list_leads_page()
        data_sql = pool.fetch.call_args.args[0]
        count_sql = pool.fetchval.call_args.args[0]
        assert "bot_whitelist" in data_sql and "NOT EXISTS" in data_sql
        assert "bot_whitelist" in count_sql and "NOT EXISTS" in count_sql


class TestListLeadsForExportIncludesClients:
    async def test_export_still_includes_whitelisted(self, pool):
        """Экспорт CSV — все лиды, включая клиентов (там есть колонка «Клиент»)."""
        pool.fetch.return_value = []
        await db.list_leads_for_export()
        sql = pool.fetch.call_args.args[0]
        assert "NOT EXISTS (SELECT 1 FROM bot_whitelist" not in sql


class TestEventLeadCandidatesWhitelist:
    async def test_excludes_whitelist_by_canon(self, pool):
        """Ручная рассылка дня ивента не должна брать whitelist (2026-10-15)."""
        pool.fetch.return_value = []
        await db.event_lead_candidates()
        sql = pool.fetch.call_args.args[0]
        assert "bot_whitelist" in sql and "w.phone IS NULL" in sql and "wa_521" in sql


class TestWhitelistSearch:
    def test_digits_search_by_last_10(self):
        """Любой формат номера → поиск по последним 10 цифрам (wa_52…/wa_521… оба найдутся)."""
        where, args = db._whitelist_search_where("+52 1 55 1234 5678")
        assert "w.phone LIKE $2" in where and args[1] == "%5512345678%"

    def test_name_search_no_phone_clause(self):
        """Имя без цифр → только ILIKE, номер не сравниваем (раньше '' матчил всех)."""
        where, args = db._whitelist_search_where("Carlos")
        assert "LIKE $2" not in where and args == ["%Carlos%"]

    def test_empty_search_no_where(self):
        assert db._whitelist_search_where("  ") == ("", [])

    def test_like_metachars_escaped(self):
        _, args = db._whitelist_search_where("50%_x")
        assert args[0] == "%50\\%\\_x%"


class TestDailyCounterKeyMexico:
    """Антибан-счётчик: сутки по Мехико (UTC-6), не по UTC."""

    @pytest.mark.parametrize("utc, day", [
        (datetime(2026, 11, 18, 0, 30, tzinfo=timezone.utc), "2026-11-17"),   # 17.11 18:30 MX
        (datetime(2026, 11, 18, 5, 59, tzinfo=timezone.utc), "2026-11-17"),   # 17.11 23:59 MX
        (datetime(2026, 11, 18, 6, 0, tzinfo=timezone.utc), "2026-11-18"),    # 18.11 00:00 MX
        (datetime(2026, 11, 18, 23, 0, tzinfo=timezone.utc), "2026-11-18"),   # 18.11 17:00 MX
    ])
    def test_key_uses_mexico_date(self, utc, day):
        assert db._daily_counter_key("cold_followups", now=utc) == f"counter:cold_followups:{day}"


class TestAddDailyAmountAtomic:
    async def test_single_upsert_statement(self, pool):
        """Расход режима rag за сутки — один INSERT … ON CONFLICT (без чтения и записи
        отдельно: параллельные ответы не теряют приращения, code-review 2026-10-22)."""
        pool.fetchrow.return_value = {"value": "1.250000"}
        assert await db.add_daily_amount("rag_cost_usd", 0.25) == 1.25
        sql, key, amount = pool.fetchrow.call_args.args
        assert "ON CONFLICT (key) DO UPDATE" in sql and "+ EXCLUDED.value::numeric" in sql
        assert "rag_cost_usd" in key and amount == "0.250000"
        pool.execute.assert_not_called()
