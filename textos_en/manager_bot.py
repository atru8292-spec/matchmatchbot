"""Английский для бота «Лиды» (manager_bot.py): ответы на команды, ответы после нажатия кнопок, всплывающие
подсказки на кнопке (answerCallbackQuery), подписи кнопок. Без ИИ (владелица 2026-12-10).

Слова как в CRM (miniapp/src/lib/i18n.ts EN): этапы воронки, «Give back to the bot», «Stop writing», «Not accepted».
Короткие слова — только регулярками с привязкой к месту (весь текст, «Этап: …», строка «О нём: …»): REGLAS идут
раньше всех PARES всех частей и не должны портить чужие длинные фразы.
"""
from __future__ import annotations

import re

# номер лида в тексте (цифры, tg_…): без пробелов и кириллицы
_D = r"([^\sА-Яа-яЁё]+)"
_NO_CYR = r"(?![А-Яа-яЁё])"

# Этапы воронки (funnel.FUNNEL_STAGES) — как в CRM (stage.* в i18n.ts)
ETAPAS = {
    "Новый": "New",
    "Общаемся": "Talking",
    "Ждём фото": "Waiting for photo",
    "Подходит": "Good fit",
    "Узнал цену": "Knows the price",
    "Созвон назначен": "Call booked",
    "Клиент агентства": "Agency client",
    "Купил билет": "Bought a ticket",
    "Не подошёл": "Not a fit",
    "Не купил": "Didn't buy",
    "Лист ожидания": "Waiting list",
}

# Всплывающие подсказки на кнопке и короткие подписи кнопок — только когда это ВЕСЬ текст
TOASTS = {
    "Нет доступа": "No access",
    "Сообщение недоступно": "Message is no longer available",
    "Не понял действие": "Unknown action",
    "Неизвестное действие": "Unknown action",
    "Ошибка": "Error",
    "Отменено": "Cancelled",
    "Устарело": "Expired",
    "Закрыто": "Closed",
    "Уже включён": "Already on",
    "Включён": "Turned on",
    "Готово": "Done",
    "Не нашла": "Not found",
    "Убрала": "Removed",
    "Это список прошлого ивента": "This is the list for a past event",
    "Подтверждено": "Confirmed",
    "Уже подтверждено": "Already confirmed",
    "Одобрено": "Approved",
    "Просим другое": "Asking for another",
    "Отклонено": "Rejected",
    "Уже решено": "Already decided",
    "Уже не общаюсь": "Bot already stopped",
    "Не получилось": "Didn't work",
    "Бот не пишет": "The bot doesn't write",
    "Подходит": "Fits",
    "Чат ведет человек": "A person handles the chat",
    "Просим фото": "Asking for a photo",
    "За что оплата?": "What is the payment for?",
    "Оплата подтверждена": "Payment confirmed",
    # кнопки подтверждения включения бота
    "Да, включить": "Yes, turn on",
    "Отмена": "Cancel",
}

_KTO = {"Клиент": "Lead", "Оператор": "Person", "Бот": "Bot"}


def _alts(d: dict) -> str:
    return "|".join(re.escape(k) for k in sorted(d, key=len, reverse=True))


def _sobre(m: re.Match) -> str:
    """Строка карточки «О нём: возраст 35, холост, CDMX, abogado»."""
    s = m.group(1)
    s = re.sub(r"(?<![А-Яа-яЁё])возраст (\d+)", r"age \1", s)
    s = re.sub(r"(?<![А-Яа-яЁё])не холост" + _NO_CYR, "not single", s)
    s = re.sub(r"(?<![А-Яа-яЁё])холост" + _NO_CYR, "single", s)
    return "About him: " + s


REGLAS = [
    # весь текст — короткая подсказка на кнопке или подпись кнопки
    (r"\A(" + _alts(TOASTS) + r")\Z", lambda m: TOASTS[m.group(1)]),
    # этап воронки после «Этап: », в заголовке /leads, в строке списка лидов, после «номер → »
    (r"(?m)(Этап: |лиды · |^• [^\n]*? — |\d → )(" + _alts(ETAPAS) + r")" + _NO_CYR,
     lambda m: m.group(1) + ETAPAS[m.group(2)]),
    # карточка лида
    (r"О нём: ([^\n]*)", _sobre),
    (r"(?m)^  (Клиент|Оператор|Бот): ", lambda m: f"  {_KTO[m.group(1)]}: "),
    (r"(?m)^📇 лид$", "📇 lead"),
    # /help: «(с подтверждением)» — правило digest «(с …)» → «(since …)» может сработать раньше, ловим оба вида
    (r"▶️ /start_bot — включить бота \((?:с|since) подтверждением\)", "▶️ /start_bot — turn the bot on (asks to confirm)"),
    (r"\bадминистратору\b", "the admin"),
    # фото на проверке / соцсеть вместо фото (номер внутри фразы)
    (r"🔄 Бот попросил у " + _D + r" другое фото\.", r"🔄 The bot asked \1 for another photo."),
    (r"По фото " + _D + r" уже решили\.", r"The photo of \1 was already decided."),
    (r"⚠️ Бот уже не пишет " + _D + r", действие отменено\.",
     r"⚠️ The bot already stopped writing to \1, action cancelled."),
    (r"⚠️ Бот не пишет " + _D + r" \(стоп или клиент агентства\), действие отменено\.",
     r"⚠️ The bot doesn't write to \1 (stopped or an agency client), action cancelled."),
    (r"По " + _D + r" уже решили, бот ведет переписку сам\.",
     r"\1 is already decided, the bot handles the chat itself."),
    (r"✅ Профиль одобрен\. Чат с " + _D + r" ведет человек, поэтому бот не пишет\. "
     r"Чтобы бот продолжил, нажми «Вернуть боту»\.",
     r"✅ Profile approved. A person handles the chat with \1, so the bot doesn't write. "
     r"To let the bot continue, tap «Give back to the bot»."),
    (r"Чат с " + _D + r" ведет человек, бот не пишет\. Попроси фото сама\.",
     r"A person handles the chat with \1, the bot doesn't write. Ask him for a photo yourself."),
    (r"📸 Бот попросил у " + _D + r" фото\.", r"📸 The bot asked \1 for a photo."),
    (r"⚠️ Не получилось попросить фото у " + _D + r"\. Напиши ему сама\.",
     r"⚠️ Couldn't ask \1 for a photo. Write to him yourself."),
    # оплата
    (r"За что оплата у " + _D + r"\?", r"What is the payment from \1 for?"),
    # опрос после ивента
    (r"✅ Список опроса после ивента (\S*) подтверждён: (\d+) гостей\.",
     r"✅ Survey list for the event on \1 confirmed: \2 guests."),
]

PARES = [
    # ===== /help =====
    ("👋 Привет! Я помогаю вести переписку с новыми людьми.", "👋 Hi! I help you handle chats with new people."),
    ("🗂 /crm — открыть панель CRM (мини-апп)", "🗂 /crm — open the CRM panel (mini app)"),
    ("Активные лиды:\n", "Active leads:\n"),
    ("📋 /leads — список активных", "📋 /leads — list of active leads"),
    ("📇 /lead и номер — карточка лида (переписка, статус)", "📇 /lead + number — lead card (chat, status)"),
    ("\nПереписка:\n", "\nChats:\n"),
    ("✋ /takeover и номер — вести переписку вручную (бот замолкает)",
     "✋ /takeover + number — reply yourself (the bot goes silent)"),
    ("🤖 /release и номер — вернуть боту (бот снова отвечает)",
     "🤖 /release + number — give back to the bot (the bot replies again)"),
    ("🔕 /stop и номер — перестать отвечать человеку", "🔕 /stop + number — stop writing to this person"),
    ("Клиенты из списка (бот им не пишет):", "Clients on the list (the bot doesn't write to them):"),
    ("⭐ /client_add и номер — отметить клиента", "⭐ /client_add + number — mark as a client"),
    ("➖ /client_remove и номер — убрать из клиентов", "➖ /client_remove + number — remove from clients"),
    ("📃 /clients — список клиентов", "📃 /clients — list of clients"),
    ("\nИвент:\n", "\nEvent:\n"),
    ("🎟 /event — настройки ивента и ссылок", "🎟 /event — event and link settings"),
    ("📅 /set_event дата время | адрес — задать ивент", "📅 /set_event date time | address — set the event"),
    ("💳 /set_event_link url — ссылка оплаты/брони", "💳 /set_event_link url — payment/booking link"),
    ("🖼 /set_invitation url — картинка-приглашение (+ /invitation_on)",
     "🖼 /set_invitation url — invitation image (+ /invitation_on)"),
    ("📚 /set_course_link url — ссылка на курсы", "📚 /set_course_link url — course link"),
    ("Управление ботом (кнопки внизу экрана):", "Bot control (buttons at the bottom of the screen):"),
    ("⏸ /stop_bot — остановить бота (сразу)", "⏸ /stop_bot — stop the bot (right away)"),
    ("📊 /status — статус бота", "📊 /status — bot status"),
    ("💡 Проще всего — жать кнопки под сообщениями.", "💡 The easiest way is to tap the buttons under messages."),
    ("Не знаю такой команды 🤔", "I don't know this command 🤔"),

    # ===== кнопки =====
    ("⏸ Остановить бота", "⏸ Stop the bot"),
    ("▶️ Включить бота", "▶️ Turn the bot on"),
    ("📊 Статус", "📊 Status"),
    ("✍️ Написать для доступа", "✍️ Ask for access"),
    ("🗂 Открыть CRM", "🗂 Open CRM"),
    # кнопки карточки и оплаты (escalation.card_action_kb / payment_target_kb): те же слова, что в textos_en/escalation
    ("💬 Открыть переписку в WhatsApp", "💬 Open chat in WhatsApp"),
    ("↩️ Вернуть боту", "↩️ Give back to the bot"),
    ("✋ Общаться лично", "✋ Reply myself"),
    ("🚫 Бот больше не пишет", "🚫 Stop writing"),
    ("🎟 Оплата за ивент", "🎟 Payment for the event"),
    ("⭐ Оплата услуги (клиент)", "⭐ Payment for personalized matchmaking (client)"),

    # ===== доступ, CRM, общие =====
    ("🔒 Это закрытый личный бот — доступ только у своих.", "🔒 This is a private bot, only for the team."),
    ("Если нужен доступ, напиши ", "If you need access, write to "),
    ("Панель MatchMatch CRM — открой кнопкой ниже 👇", "MatchMatch CRM panel — open it with the button below 👇"),
    ("Кнопки управления ботом — внизу экрана 👇", "Bot control buttons are at the bottom of the screen 👇"),
    ("⚠️ Что-то пошло не так, отметь в CRM.", "⚠️ Something went wrong, mark it in the CRM."),
    ("⚠️ Что-то пошло не так.", "⚠️ Something went wrong."),

    # ===== пауза / включение / статус =====
    ("⏸ Бот остановлен. Сейчас лидам отвечаешь только ты. Новые сообщения сохраняются, ничего не теряется.",
     "⏸ The bot is stopped. Right now only you reply to leads. New messages are saved, nothing gets lost."),
    ("Включение бота из Телеграма пока закрыто. Напиши Арине.",
     "Turning the bot on from Telegram is closed for now. Write to Arina."),
    ("Бот уже на паузе. Лидам сейчас отвечаешь только ты.",
     "The bot is already paused. Right now only you reply to leads."),
    ("⏸ Бот остановлен (кем: ", "⏸ Bot stopped (by: "),
    ("▶️ Бот включён (кем: ", "▶️ Bot turned on (by: "),
    ("Бот уже включён и отвечает лидам.", "The bot is already on and replying to leads."),
    ("Включить бота? Он начнёт отвечать лидам.", "Turn the bot on? It will start replying to leads."),
    ("Отменено, бот остаётся на паузе.", "Cancelled, the bot stays paused."),
    ("Подтверждение устарело. Нажми «▶️ Включить бота» ещё раз.",
     "The confirmation expired. Tap «▶️ Turn the bot on» again."),
    ("▶️ Бот включён и отвечает лидам. Кто писал во время паузы, бот не подхватит: их открывай вручную.",
     "▶️ The bot is on and replying to leads. It won't pick up people who wrote during the pause: "
     "open those chats yourself."),
    ("📊 Статус\n", "📊 Status\n"),
    ("(⏸ на паузе)", "(⏸ paused)"),
    ("(▶️ отвечает лидам)", "(▶️ replying to leads)"),
    ("(авто-рассылки вкл)", "(scheduled messages on)"),
    ("(авто-рассылки выкл)", "(scheduled messages off)"),
    ("(ивент вкл)", "(event on)"),
    ("(ивент выкл)", "(event off)"),
    ("Лидов в ручном режиме: ", "Leads in manual mode: "),
    ("Расход rag сегодня: не прочитался", "rag spend today: couldn't read it"),
    ("Расход rag сегодня: ", "rag spend today: "),
    (" ⚠️ больше $5 за день", " ⚠️ over $5 per day"),

    # ===== /leads и карточка =====
    ("📋 Активные лиды", "📋 Active leads"),
    ("\n\nПока никого.", "\n\nNo one yet."),
    ("без имени", "no name"),
    (" ✋ отвечает человек", " ✋ a person replies"),
    ("👉 Подробнее: /lead и номер", "👉 Details: /lead + number"),
    ("Этап: ", "Stage: "),
    ("🔕 Бот больше не пишет\n", "🔕 The bot no longer writes to him\n"),
    ("Отвечает человек, бот молчит ✋", "A person replies, the bot is silent ✋"),
    ("Отвечает бот 🤖", "The bot replies 🤖"),
    ("⏳ Ждет одобрения: вместо фото прислал ", "⏳ Waiting for approval: instead of a photo he sent "),
    ("💬 Последняя переписка:", "💬 Recent messages:"),
    ("  (пусто)", "  (empty)"),
    ("[медиа]", "[media]"),
    ("Еще фото, которые бот не принял: ", "More photos the bot didn't accept: "),
    (". Они в CRM с пометкой «Не подошло».", ". They're in the CRM marked «Not accepted»."),

    # ===== команды по номеру =====
    ("Не нашла такого человека: ", "Couldn't find this person: "),
    ("Не похоже на номер: ", "Doesn't look like a number: "),
    ("Формат: /lead и номер", "Format: /lead + number"),
    ("Формат: /takeover и номер", "Format: /takeover + number"),
    ("Формат: /release и номер", "Format: /release + number"),
    ("Формат: /stop и номер", "Format: /stop + number"),
    ("Формат: /client_remove и номер", "Format: /client_remove + number"),
    ("Формат: /client_add, номер и кто это (например: /client_add 5215512345678 клиент с прошлого месяца)",
     "Format: /client_add, number and who it is (for example: /client_add 5215512345678 client since last month)"),
    ("✋ Бот молчит в чате с ", "✋ The bot is silent in the chat with "),
    ("🤖 Бот снова отвечает в чате с ", "🤖 The bot replies again in the chat with "),
    ("🤖 Бот снова отвечает ", "🤖 The bot replies again to "),
    ("🔕 Бот больше не пишет ", "🔕 The bot no longer writes to "),
    (" — добавлен в клиенты. Бот ему не пишет.", " — added to clients. The bot doesn't write to him."),
    (" — убран из клиентов. Бот снова отвечает.", " — removed from clients. The bot replies again."),
    ("Пока нет клиентов.", "No clients yet."),
    ("⭐ Клиенты:", "⭐ Clients:"),

    # ===== ивент (/event и /set_*) =====
    ("🎟 Ивент\n", "🎟 Event\n"),
    ("Статус: включён ✅", "Status: on ✅"),
    ("Статус: выключен ⛔", "Status: off ⛔"),
    ("Дата: ", "Date: "),
    ("Время: ", "Time: "),
    ("Адрес: ", "Address: "),
    ("Ссылка оплаты/брони: ", "Payment/booking link: "),
    ("Картинка-приглашение: готова ✅", "Invitation image: ready ✅"),
    ("Картинка-приглашение: не готова ⛔", "Invitation image: not ready ⛔"),
    ("URL картинки: ", "Image URL: "),
    ("📚 Ссылка на курсы: ", "📚 Course link: "),
    ("— (не задана, курсы не предлагаются)", "— (not set, courses are not offered)"),
    ("Изменить: /set_event", "Change: /set_event"),
    ("Оплата: /set_event_link <url>   Курсы: /set_course_link <url>",
     "Payment: /set_event_link <url>   Courses: /set_course_link <url>"),
    ("Картинка: /set_invitation <url>, потом /invitation_on", "Image: /set_invitation <url>, then /invitation_on"),
    ("Формат: /set_event_link <url>", "Format: /set_event_link <url>"),
    ("💳 Ссылка на оплату/бронь сохранена — попадёт в напоминания об ивенте.",
     "💳 Payment/booking link saved — it will go into the event reminders."),
    ("Формат: /set_course_link <url>", "Format: /set_course_link <url>"),
    ("📚 Ссылка на курсы сохранена — применится сразу во всех сообщениях, где предлагаем курсы.",
     "📚 Course link saved — it applies right away to all messages where we offer courses."),
    ("Формат: /set_event ГГГГ-ММ-ДД ЧЧ:ММ | Адрес\nНапример: ",
     "Format: /set_event YYYY-MM-DD HH:MM | Address\nFor example: "),
    ("Дата должна быть ГГГГ-ММ-ДД, а не ", "The date must be YYYY-MM-DD, not "),
    ("Не хватает адреса после «|».", "The address after «|» is missing."),
    ("Не хватает времени. Формат: /set_event 2026-08-15 20:30 | Адрес",
     "The time is missing. Format: /set_event 2026-08-15 20:30 | Address"),
    ("🎟 Ивент включён.", "🎟 Event is on."),
    ("Напоминания уйдут за день и в день ивента.", "Reminders will go out the day before and on the event day."),
    ("⛔ Ивент выключен — напоминания слаться не будут.", "⛔ Event is off — no reminders will be sent."),
    ("Формат: /set_invitation <url картинки>", "Format: /set_invitation <image url>"),
    ("Нужен URL (http…), а не ", "Need a URL (http…), not "),
    ("🖼 URL картинки сохранён. Пока НЕ отправляется — включи /invitation_on, когда убедишься что картинка та.",
     "🖼 Image URL saved. It is NOT sent yet — turn on /invitation_on once you've checked it's the right image."),
    ("Сначала задай картинку: /set_invitation <url>", "First set the image: /set_invitation <url>"),
    ("✅ Картинка-приглашение готова — бот будет её отправлять.",
     "✅ The invitation image is ready — the bot will send it."),
    ("⛔ Отправка картинки-приглашения выключена.", "⛔ Sending the invitation image is off."),

    # ===== опрос после ивента =====
    (" убран из опроса после ивента ", " removed from the survey after the event on "),
    (" Опрос сейчас выключен (post_event_survey_enabled=0): не уйдёт.",
     " The survey is off right now (post_event_survey_enabled=0): it won't be sent."),

    # ===== фото на проверке / соцсеть =====
    ("✅ Фото ок! Бот продолжает переписку с ", "✅ Photo OK! The bot continues the chat with "),
    ("🔕 Фото не подошло, бот больше не пишет ", "🔕 The photo didn't fit, the bot no longer writes to "),
    ("⚠️ Решение записала, но бот не смог написать ", "⚠️ Decision saved, but the bot couldn't write to "),
    ("✅ Профиль подходит. Бот продолжает переписку с ", "✅ Profile is fine. The bot continues the chat with "),
    ("⚠️ Профиль одобрен, но бот не смог написать ", "⚠️ Profile approved, but the bot couldn't write to "),
    (". Напиши ему сама.", ". Write to him yourself."),

    # ===== оплата =====
    ("✅ Оплата подтверждена, ", "✅ Payment confirmed, "),
    ("✅ Оплата за ивент подтверждена, ", "✅ Event payment confirmed, "),
    ("✅ Оплата услуги подтверждена, ", "✅ Personalized matchmaking payment confirmed, "),
]
