"""Конфигурация приложения — все настройки берутся из .env.

В блоке 1 реально используется только WAZZUP_WEBHOOK_SECRET.
Остальные поля — заготовки под следующие блоки (значения пустые по умолчанию,
чтобы сервер поднимался без полного .env).
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # extra="ignore" — лишние переменные в .env (Supabase/OpenAI/Telegram)
    # не роняют загрузку, пока соответствующие поля не добавлены.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ===== Wazzup — приём вебхука (блок 1) =====
    # Секрет в URL вебхука: у Wazzup нет подписи, поэтому защищаемся секретным путём.
    # Без дефолта намеренно: если переменной нет в .env — приложение упадёт при
    # старте (fail-fast), чтобы не принимать вебхуки с общеизвестным секретом.
    wazzup_webhook_secret: str

    # ===== Wazzup — отправка (sender.py: текст и картинки) =====
    wazzup_token: str = ""
    wazzup_channel_id: str = ""

    # ===== Supabase Postgres (блок 2) =====
    # Полный DSN из Supabase → Connect → Session pooler (порт 5432, sslmode=require).
    # Пусто → БД не подключается (пул не создаётся), сервис работает без БД.
    supabase_db_dsn: str = ""

    # ===== OpenAI (блок 6) =====
    openai_api_key: str = ""
    openai_chat_model: str = "gpt-4.1"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_temperature: float = 0.3
    openai_vision_model: str = "gpt-4o-mini"  # фото-модерация (блок 9)
    openai_whisper_model: str = "gpt-4o-transcribe"  # голосовые (voice.py): лучше whisper-1 на шуме и «MatchMatch», $0.006/мин (сравнение 2026-11-03)

    # ===== Supabase Storage (блок 9) =====
    supabase_url: str = ""
    supabase_service_key: str = ""
    supabase_storage_bucket: str = "lead-photos"
    # Медиа с ивентов (фото/видео) — отдельный bucket: у lead-photos лимит 10 МБ и только
    # image-MIME, а видео до 16 МБ + mp4. event-media: public, 20 МБ, image+video/mp4.
    supabase_event_media_bucket: str = "event-media"

    # ===== Telegram-алерты (блок 8) =====
    # Бот «Лиды» — business-алерты Ане (эскалация/VIP/блок).
    tg_manager_bot_token: str = ""
    tg_manager_chat_id: str = ""
    # Бот «Ошибки» — technical-алерты разработке (рантайм-сбои).
    tg_alerts_bot_token: str = ""
    tg_alerts_chat_id: str = ""
    # Отдельный бот-песочница для живого теста AI (scripts/telegram_test_bot.py) —
    # не для лидов, не для алертов, только ручное тестирование сценариев.
    tg_test_bot_token: str = ""

    # ===== Бот для лидов в Telegram (2026-11-25, вместо WhatsApp) =====
    # Лиды пишут боту, ответы идут тем же конвейером, что и в WhatsApp (ключ лида 'tg_<user_id>').
    # Пустой токен → канал выключен (вебхук отвечает 403, отправка в tg_ не уходит).
    tg_lead_bot_token: str = ""
    tg_lead_bot_username: str = "thematchmatchagencybot"   # для ссылок с меткой источника (lead_links)
    # Секрет вебхука: в пути /webhook/tglead/<secret> И в заголовке X-Telegram-Bot-Api-Secret-Token
    # (Telegram шлёт его, если задан в setWebhook). Пусто → эндпоинт отвергает всё.
    tg_lead_webhook_secret: str = ""
    # Тестеры (Telegram user_id через запятую): бот отвечает им всегда, даже на общей паузе.
    tg_lead_testers: str = ""
    # false (по умолчанию) — бот отвечает ТОЛЬКО тестерам; остальным молчит и ничего не пишет в базу.
    # true ставится только по явному «пускаем в прод» владелицы.
    tg_lead_open: bool = False

    # ===== Менеджер-бот (блок 11) =====
    # Секрет в пути вебхука Telegram (как у Wazzup): /webhook/telegram/<secret>.
    # Пусто → эндпоинт отвергает любые запросы (fail-safe, команды не принимаются).
    tg_webhook_secret: str = ""
    # Кто может слать команды/жать кнопки (Telegram user_id через запятую). Пусто →
    # дефолт {tg_manager_chat_id, tg_alerts_chat_id} (Аня + разработка). В личке
    # user_id == chat_id, поэтому chat_id админов подходят напрямую.
    tg_manager_admin_ids: str = ""
    # Контакт для запроса доступа (показывается чужим в ответе «закрытый бот»).
    # Telegram-хендл с @; кнопка ведёт на t.me/<хендл>.
    support_contact: str = "@arinashrr"

    # ===== Антибан follow-up (планировщик, блок 13) =====
    # Не слать догон, если лид писал за последние N часов (активный ≠ молчун).
    followup_quiet_hours: int = 24
    # Суточный лимит ХОЛОДНЫХ догонов/реактивации (#33/#36/#38) — антибан по номеру.
    # Тёплые напоминания (ивент/звонок) под этот лимит НЕ попадают.
    cold_followup_daily_cap: int = 30
    # Защита от залпа при включении планировщика: холодный догон только тем, кто писал
    # не раньше N дней назад. Лестница 2→5→10 дн. укладывается в 21 день, а «старый хвост»
    # (лиды, которым бот не отвечал на паузе) не получит пачку догонов разом.
    followup_max_silence_days: int = 21

    # ===== Google (Calendar автозапись звонков #53 + Sheets гостевой список) =====
    # Один сервис-аккаунт на оба API; JSON-ключ лежит на сервере (права 600).
    google_service_account_file: str = "/opt/matchmatch-bot/google-service-account.json"
    google_calendar_id: str = ""   # id общего календаря (с 2026-10-28 — календарь Ани)
    # Прежние календари (через запятую): брони без сохранённого календаря ищутся в текущем, потом в этих
    google_calendar_old_ids: str = "atru8292@gmail.com"
    google_sheet_id: str = ""      # id нашей книги (анкеты «Solicitudes» и пр.)
    google_guest_sheet_id: str = ""  # id БОЕВОЙ книги гостевого списка Ани (отдельная книга)
    # Ссылка Google Meet в событии звонка и почта лида в участниках (2026-10-27). Сервисный аккаунт без
    # делегирования домена Google Workspace этого не может (календарь — личный gmail), поэтому по умолчанию выкл.
    google_meet_enabled: bool = False
    # Вход Ани через OAuth (2026-10-28): события со ссылкой Meet и гостями — от её имени. В каталоге (вне git,
    # права 600): google-oauth-web-client.json (клиент Web application), google-oauth-token.json (её refresh
    # token), google-oauth-state.json (ссылка для входа), google-oauth-alert.txt (когда был алерт «слетел»).
    google_oauth_dir: str = "/etc/matchmatch-bot"

    @property
    def manager_admin_ids(self) -> frozenset[int]:
        """Множество разрешённых Telegram user_id для менеджер-бота."""
        raw = self.tg_manager_admin_ids.strip()
        if not raw:
            raw = ",".join(x for x in (self.tg_manager_chat_id, self.tg_alerts_chat_id) if x)
        out = set()
        for part in raw.split(","):
            part = part.strip()
            if part.lstrip("-").isdigit():
                out.add(int(part))
        return frozenset(out)

    @property
    def tg_manager_chat_ids(self) -> tuple[str, ...]:
        """Business-алерты (эскалация/VIP/звонки) шлём ВСЕМ получателям через запятую
        в TG_MANAGER_CHAT_ID (напр. "111,222,333") — вся команда видит одно и то же,
        а не только один человек. Одно значение без запятой работает как раньше."""
        return tuple(p.strip() for p in self.tg_manager_chat_id.split(",") if p.strip())

    # ===== Мини-CRM (Telegram Mini App, /api/mini/*) =====
    # Dev-режим: обход проверки Telegram initData для локальной разработки.
    # На ПРОДЕ обязан быть false — иначе API /api/mini/* открыт кому угодно.
    # Мини-апп открывается из менеджер-бота «Лиды», поэтому initData подписан
    # его токеном (tg_manager_bot_token) — авторизация сверяется с manager_admin_ids.
    mini_dev_mode: bool = False
    # Планировщик (фоллоу-апы/напоминания). На проде true. Выключаем (false) для
    # ЛОКАЛЬНОГО запуска против боевой БД — чтобы вторая копия приложения не слала
    # сообщения (планировщик тикает сразу на старте). Боевой инстанс не трогаем.
    scheduler_enabled: bool = True
    # Макс. возраст подписи initData (сек) — защита от повторного использования
    # старого initData (replay). 1 час (рекомендация Telegram): Mini App получает
    # свежий initData при каждом открытии, большое окно только расширяет атаку.
    mini_init_data_max_age: int = 3600
    # URL мини-аппа (Telegram Web App) для кнопки в менеджер-боте. Должен быть https
    # и на том же домене, что и /api/mini (тот же origin — без CORS).
    mini_app_url: str = "https://2-26-71-254.sslip.io/app/"
    # Вход в CRM с компьютера по паролю (crm_auth.py, 2026-11-26): секрет подписи сессий, ≥32 символов.
    # Пусто — вход по паролю выключен (Telegram-вход работает как раньше).
    crm_session_secret: str = ""

    # ===== Фильтры =====
    # Номера-исключения для silent-фильтра (тестовые/доверенные): для них НЕ применяем
    # silent по +7/кириллице. Список цифр через запятую, напр. "79635708880,79635378880".
    silent_bypass_phones: str = ""

    @property
    def silent_bypass_set(self) -> frozenset[str]:
        """Канонические 'wa_<digits>' номера-исключения silent-фильтра (мексиканские
        приводятся к 'wa_521…' — см. phones.canonical_phone)."""
        from phones import canonical_set
        return canonical_set(self.silent_bypass_phones.split(",")) | self.tg_lead_tester_keys

    @property
    def tg_lead_tester_keys(self) -> frozenset[str]:
        """Ключи лидов 'tg_<id>' тестеров Telegram-бота (мусор в списке пропускаем)."""
        return frozenset("tg_" + x.strip() for x in self.tg_lead_testers.split(",")
                         if x.strip().isdigit())


settings = Settings()
