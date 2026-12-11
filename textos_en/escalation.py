"""Английский для алертов команде из escalation.py (бизнес-алерты: бот «Лиды»). Без ИИ, только словарь.

Техничка разработке (notify_error, notify_tech_report, notify_openai_quota, notify_tg_closed, _no_llega, send_dev,
notify_dev) не переводится: Рите она не приходит.

Слова как в CRM (miniapp/src/lib/i18n.ts, EN): «Вернуть боту» = Give back to the bot, «Бот больше не пишет» =
Stop writing, «Открыть профиль» = Open profile, «Попросить фото» = Ask for a photo, стадии воронки = stage.*.

Защита от чужих коротких правил: в других частях (motivos, digest, manager_bot) будут регулярки на короткие слова
(\\bлид\\b, \\bзвонок\\b, \\bРита\\b…). Их REGLAS идут после наших, но ДО всех PARES — и испортили бы наши фразы
с этими словами. Поэтому фразы с короткими словами (_CORTAS) уходят в REGLAS как точный текст (re.escape),
от длинных к коротким, — они срабатывают раньше чужих регулярок. Остальные фразы — обычные PARES.
Свои правила на одиночные слова («лид» без имени, имена ведущих) — только по контексту, чтобы не трогать чужие тексты.
"""
from __future__ import annotations

import re

# ===== Правила с порядком слов / числами (идут первыми) =====
_MESES = (("января", "January"), ("февраля", "February"), ("марта", "March"), ("апреля", "April"),
          ("мая", "May"), ("июня", "June"), ("июля", "July"), ("августа", "August"),
          ("сентября", "September"), ("октября", "October"), ("ноября", "November"), ("декабря", "December"))

_REGLAS_ORDEN: list[tuple[str, str]] = [
    # даты опроса: «12 декабря» → «December 12» (до фразы про опрос)
    *[(rf"\b(\d{{1,2}}) {ru}\b", rf"{en} \1") for ru, en in _MESES],
    # notify_encuesta_lista
    (r"📋 Опрос после ивента (.+?): уйдет (.+?) в 12:00 \(Мехико\) этим гостям \((\d+)\)\.",
     r"📋 Post-event survey for \1: goes out \2 at 12:00 (Mexico City) to these guests (\3)."),
    # notify_red_social (напоминание)
    (r"⏰ Уже (\d+) ч ждет одобрения\. ", r"⏰ Waiting for approval for \1 h. "),
    # notify_muchas_sin_respuesta
    (r"🙋 Много вопросов без ответа подряд \((\d+)\), подключись",
     r"🙋 \1 questions in a row with no answer, step in"),
    # notify_feedback_digest
    (r"… и ещё (\d+): в мини-CRM, в заметках лидов", r"… and \1 more: in the mini CRM, in the leads' notes"),
    # notify_separado: «Написал, что separado: …»
    (r"💍 Написал, что (.+?): бот считает не в браке, разговор идёт дальше",
     r"💍 Wrote that he is \1: the bot counts him as not married, the conversation goes on"),
    # notify_calendar_change
    (r"🗓 Звонок перенесли в календаре на (\d\d\.\d\d \d\d:\d\d) \(Мехико\), в CRM обновлено",
     r"🗓 The call was moved in the calendar to \1 (Mexico City), updated in CRM"),
    # notify_guest_list_issue: причины с названием вкладки
    (r"вкладки «([^»\n]*)» нет в книге \(агентство ещё не создала лист\)",
     r"the «\1» tab is not in the workbook (the sheet hasn't been created yet)"),
    (r"во вкладке «([^»\n]*)» нет свободных слотов", r"the «\1» tab has no free slots"),
    (r"во вкладке «([^»\n]*)» не найден заголовок Men \(неожиданный макет\)",
     r"no Men header found in the «\1» tab (unexpected layout)"),
    (r"ошибка записи во вкладку «([^»\n]*)»", r"error writing to the «\1» tab"),
    # notify_english_lead: другой язык (названия из filters._OTROS_IDIOMAS)
    (r"(?<=\()немецкий(?=\))", "German"),
    (r"(?<=\()португальский(?=\))", "Portuguese"),
    (r"(?<=\()французский(?=\))", "French"),
    (r"(?<=\()итальянский(?=\))", "Italian"),
    # notify_call_ready: почты нет
    (r"(?m)^Email: не дал$", "Email: not given"),
]

# ===== Постоянные куски текста (как в escalation.py, между {подстановками}) =====
_TEXTOS: list[tuple[str, str]] = [
    # --- общие строки и подсказки (_wa_link, _send_business_alert) ---
    ("в мини-CRM (лид из Telegram-бота)", "in the mini CRM (lead from the Telegram bot)"),
    ("лично: t.me/", "directly: t.me/"),
    (" (сначала «Общаться лично»)", " (first tap «Reply myself»)"),
    ("тел.: ", "phone: "),
    ("🗂 В CRM: ", "🗂 In CRM: "),
    ("Последнее сообщение: ", "Last message: "),
    ("Последний: ", "Last one: "),
    ("Сообщение: ", "Message: "),
    ("Причина: ", "Reason: "),
    ("Лид: ", "Lead: "),
    ("Гость: ", "Guest: "),
    ("Имя: ", "Name: "),
    ("Номер: ", "Number: "),
    ("👉 Написать: ", "👉 Write: "),
    ("👉 Открыть чат: ", "👉 Open chat: "),
    ("👉 Чат: ", "👉 Chat: "),
    ("👉 Посмотреть переписку: ", "👉 See the chat: "),
    ("👤 Ведёт: ", "👤 Handled by: "),

    # --- кнопки (*_kb, _btn) ---
    ("✋ Общаться лично", "✋ Reply myself"),
    ("Общаться лично", "Reply myself"),                  # в кавычках в тексте: «Общаться лично»
    ("🚫 Бот больше не пишет", "🚫 Stop writing"),
    ("📇 Карточка", "📇 Lead card"),                     # и «📇 Карточка 3» в сводке отзывов
    ("↩️ Вернуть боту", "↩️ Give back to the bot"),
    ("Вернуть боту", "Give back to the bot"),            # «Вернуть боту» в тексте opt-out
    ("✅ Одобрить фото", "✅ Approve photo"),
    ("🔄 Просить другое", "🔄 Ask for another"),
    ("✅ Подтвердить оплату", "✅ Confirm payment"),
    ("🎟 Оплата за ивент", "🎟 Payment for the event"),
    ("⭐ Оплата услуги (клиент)", "⭐ Payment for personalized matchmaking (client)"),
    ("💬 Написать (отправить ссылку)", "💬 Write (send the link)"),
    ("💬 Открыть переписку в WhatsApp", "💬 Open chat in WhatsApp"),
    ("🔗 Открыть профиль", "🔗 Open profile"),
    ("✅ Подходит, бот продолжает", "✅ Fine, the bot continues"),
    ("📸 Попросить фото", "📸 Ask for a photo"),
    ("❌ гость не пришёл", "❌ guest didn't come"),        # гость без имени
    (" не пришёл", " didn't come"),
    ("✅ Подтвердить список", "✅ Confirm list"),

    # --- notify_escalation ---
    ("🤍 Клиент готов к следующему шагу", "🤍 Lead is ready for the next step"),
    ("⚠️ Бот уже замолчал, просто напиши лиду", "⚠️ The bot has gone silent, just write to the lead"),
    # стадии воронки (funnel.FUNNEL_STAGES), слова как в CRM (stage.*)
    ("Стадия: Новый", "Stage: New"),
    ("Стадия: Общаемся", "Stage: Talking"),
    ("Стадия: Ждём фото", "Stage: Waiting for photo"),
    ("Стадия: Подходит", "Stage: Good fit"),
    ("Стадия: Узнал цену", "Stage: Knows the price"),
    ("Стадия: Созвон назначен", "Stage: Call booked"),
    ("Стадия: Клиент агентства", "Stage: Agency client"),
    ("Стадия: Купил билет", "Stage: Bought a ticket"),
    ("Стадия: Не подошёл", "Stage: Not a fit"),
    ("Стадия: Не купил", "Stage: Didn't buy"),
    ("Стадия: Лист ожидания", "Stage: Waiting list"),
    ("Стадия: ", "Stage: "),

    # --- notify_bot_silent ---
    ("⚠️ Бот промолчал, ответь лиду сам", "⚠️ The bot stayed silent, reply to the lead yourself"),
    ("Что не прошло проверку: ", "What failed the check: "),

    # --- notify_vip ---
    ("🤍 Написал клиент из списка", "🤍 A client from the list wrote"),

    # --- notify_placeholder ---
    ("⚠️ Бот не отправил сообщение с незаполненной меткой (лиду ушло без нее). Проверь чат и настройки ивента",
     "⚠️ The bot didn't send a message with an unfilled placeholder (the lead got it without it). "
     "Check the chat and the event settings"),

    # --- notify_low_income ---
    ("Бот отключился: у лида низкооплачиваемая профессия (", "The bot switched off: the lead has a low-paid job ("),
    ("), скорее всего не потянет. Посмотри сама", "), he probably can't afford it. Take a look yourself"),

    # --- notify_english_lead ---
    ("🇬🇧 Лид пишет по-английски, ответь сама", "🇬🇧 Lead writes in English, reply yourself"),
    ("🌐 Лид пишет не по-испански (", "🌐 Lead doesn't write in Spanish ("),
    ("), ответь сама", "), reply yourself"),

    # --- notify_guest_list_issue ---
    ("📝 Гость не попал в лист ивента", "📝 Guest didn't get onto the event list"),
    ("не задана вкладка гостевого списка — укажи в настройках ивента (CRM)",
     "the guest list tab is not set — set it in the event settings (CRM)"),
    ("нет данных гостя для записи", "no guest details to write"),
    ("👉 Впиши вручную: ", "👉 Add him manually: "),

    # --- notify_block ---
    ("🔕 Бот прекратил диалог", "🔕 The bot ended the conversation"),

    # --- notify_photo_review ---
    ("📸 Фото на ручной проверке", "📸 Photo needs a manual check"),

    # --- notify_manual_inbound ---
    ("💬 Лид написал, отвечаешь ты (бот в этом чате молчит)", "💬 Lead wrote, you reply (the bot is silent in this chat)"),

    # --- notify_payment ---
    ("💰 Возможно, лид оплатил, проверь", "💰 Lead may have paid, check"),
    ("💰 Лид сообщил об оплате", "💰 Lead says he paid"),
    ("👉 Проверь и подтверди: ", "👉 Check and confirm: "),

    # --- notify_partial_answer ---
    ("ℹ️ Бот ответил не на всё", "ℹ️ The bot didn't answer everything"),
    ("Без ответа (нет проверенных фактов):", "No answer (no verified facts):"),

    # --- notify_guest_paid ---
    ("ℹ️ Купил билет на ивент и написал, бот молчит. Ответь ему сам(а)",
     "ℹ️ Bought an event ticket and wrote, the bot is silent. Reply to him yourself"),

    # --- notify_reembolso ---
    ("💸 Возврат", "💸 Refund"),
    ("⚠️ Бот ответил «Déjame revisar tu caso…» и замолчал: дальше ты",
     "⚠️ The bot replied «Déjame revisar tu caso…» and went silent: over to you"),

    # --- notify_red_social ---
    ("Вместо фото прислал соцсеть: ", "Sent a social profile instead of a photo: "),
    ("Бот ждет одобрения. Посмотри профиль: если подходит, нажми «Подходит», и бот продолжит переписку. "
     "Если нет, «Попросить фото».",
     "The bot waits for approval. Check the profile: if it's fine, tap «Fine» and the bot will continue the chat. "
     "If not, «Ask for a photo»."),
    ("⚠️ Сбой: бот не смог встать на ожидание и на следующее сообщение ответит сам, фото не засчитано. "
     "Если профиль подходит, напиши ему сама.",
     "⚠️ Glitch: the bot couldn't switch to waiting and will answer his next message itself, the photo isn't counted. "
     "If the profile is fine, write to him yourself."),

    # --- notify_muchas_sin_respuesta ---
    ("Бот ответил коротко и продолжает", "The bot replied briefly and goes on"),

    # --- notify_tercero ---
    ("👥 Пишет ассистент или родственник клиента: бот общается как с лидом, данные и фото — клиента",
     "👥 An assistant or relative writes for the client: the bot talks to them as a lead, "
     "the details and photos are the client's"),

    # --- notify_feedback ---
    ("📝 Отзыв после ивента (ответ на опрос): есть вопрос, жалоба или просьба",
     "📝 Post-event feedback (survey answer): there is a question, complaint or request"),
    ("📝 Отзыв после ивента", "📝 Post-event feedback"),
    (". Бот не отвечает, записал в заметки лида", ". The bot doesn't reply, saved it to the lead's notes"),

    # --- notify_feedback_digest ---
    ("📝 Отзывы после ивента за сутки: ", "📝 Post-event feedback in the last 24 hours: "),
    (" (бот ответил и позвал на звонок)", " (the bot replied and invited him to a call)"),

    # --- notify_encuesta_lista ---
    ("на следующий день после ивента", "the day after the event"),
    ("После ивента убери тех, кто не пришел, и нажми «Подтвердить список». Без подтверждения опрос не уйдет.",
     "After the event, remove those who didn't come and tap «Confirm list». Without confirmation the survey "
     "won't go out."),

    # --- notify_agenda_alerta ---
    ("Бот предложил: «", "The bot offered: «"),
    ("Бот пообещал прислать ссылку на звонок. Пришли ему ссылку",
     "The bot promised to send the call link. Please send him the link"),

    # --- notify_call_ready ---
    ("📞 Ивент: лид записан на звонок ", "📞 Event: lead booked for a call on "),
    ("📞 Лид записан на звонок ", "📞 Lead booked for a call on "),
    ("📞 Лид записан на ", "📞 Lead booked for "),
    (" (30 мин в календаре, ведёт ", " (30 min in the calendar, with "),
    (". Ссылка Meet ушла лиду: ", ". The Meet link was sent to the lead: "),
    (". Отправь ему ссылку на звонок", ". Send him the call link"),
    ("📞 Лид готов к созвону", "📞 Lead is ready for a call"),
    ("⏰ Ответь лиду, он ждёт времени звонка", "⏰ Reply to the lead, he is waiting for a call time"),
    ("👉 Назначь время и пришли приглашение: ", "👉 Set a time and send the invite: "),
    # CONSEJO_AMBOS (и в notify_videocall_booked, notify_call_confirm)
    ("💡 Интересует и ивент, и подбор. На звонке начни с подбора. Если к подбору не готов, предложи ближайший ивент",
     "💡 Interested in both the event and personalized matchmaking. On the call, start with personalized "
     "matchmaking. If he isn't ready for it, offer the next event"),

    # --- notify_call_request / notify_companion_question ---
    ("📞 Лид просит позвонить", "📞 Lead asks for a call"),
    ("👥 Лид спрашивает про спутника (друг, пара, группа)", "👥 Lead asks about a companion (friend, couple, group)"),
    ("⚠️ Чат в ручном режиме, бот лиду ничего не отправил", "⚠️ The chat is in manual mode, the bot sent the lead nothing"),
    ("❗️ Ручной режим НЕ включился (сбой) — нажми «Общаться лично», иначе бот ответит лиду",
     "❗️ Manual mode did NOT turn on (glitch) — tap «Reply myself», otherwise the bot will reply to the lead"),

    # --- notify_optout ---
    ("🛑 Лид отписался (opt-out)", "🛑 Lead opted out"),
    ("Больше не пишем этому номеру. Если это ошибка — «Вернуть боту».",
     "We don't write to this number anymore. If this is a mistake — «Give back to the bot»."),

    # --- notify_videocall_booked ---
    ("📅 Звонок забронирован ботом", "📅 Call booked by the bot"),
    ("⚠️ Отправь лиду ссылку на видеозвонок", "⚠️ Send the lead the video call link"),

    # --- notify_call_confirm (_CONFIRM_TITULO и строки) ---
    ("✅ Подтвердил звонок", "✅ Confirmed the call"),
    ("🕐 Просит перенести звонок — бот предлагает другое время", "🕐 Asks to move the call — the bot offers another time"),
    ("🕐 Просит перенести звонок", "🕐 Asks to move the call"),
    ("❌ Отменил звонок", "❌ Cancelled the call"),
    ("⚠️ Не подтвердил звонок (до звонка меньше часа). Звонок не отменён",
     "⚠️ Didn't confirm the call (less than an hour to go). The call is not cancelled"),
    ("✋ Чат ведет человек: бот спросил лида, когда ему удобно. Перенеси звонок сама",
     "✋ A person handles this chat: the bot asked the lead what time suits him. Move the call yourself"),
    ("✋ Ручной режим: бот лиду не ответил и звонок не трогал",
     "✋ Manual mode: the bot didn't reply to the lead and didn't touch the call"),
    ("⚠️ Из календаря НЕ убралось — убери руками", "⚠️ NOT removed from the calendar — remove it by hand"),
    ("Из календаря убрано", "Removed from the calendar"),

    # --- notify_call_analysis ---
    ("📞 Разбор созвона готов: ", "📞 Call summary ready: "),
    ("Итог по разбору: ", "Outcome from the summary: "),

    # --- notify_calendar_change ---
    ("🗓 Событие звонка не нашлось в календаре, в CRM звонок снят",
     "🗓 The call event wasn't found in the calendar, the call was removed in CRM"),
    ("Лиду бот ничего не писал: предупреди его сама", "The bot didn't write anything to the lead: let him know yourself"),
]

# Одиночные слова только по контексту (не трогают чужие тексты)
_REGLAS_CONTEXTO: list[tuple[str, str]] = [
    # _lead_name без имени → «лид»: отдельной строкой, перед номером/«·», после «Лид: »/«Гость: »/«готов: »
    (r"(?m)^лид(?= |$)", "lead"),
    (r"(?m)(?<=: )лид$", "lead"),
    (r"(?m)^(\d+)\. лид(?=: «)", r"\1. lead"),
    # гость без имени в списке опроса
    (r"(?m)^(\d+)\. гость$", r"\1. guest"),
    # кто ведет звонок: «ведёт Рита», «Ведёт: Аня»
    *[(rf"(?<=[Вв]едёт )({ru})\b|(?<=Ведёт: )({ru})\b", en)
      for ru, en in (("Аня", "Anya"), ("Рита", "Rita"), ("Мила", "Mila"), ("Арина", "Arina"))],
]

# Короткие слова, на которые в других частях могут быть регулярки: фразы с ними — в REGLAS (см. docstring)
_CORTAS = re.compile(r"(?i)\b(?:лид|бот|звонок|звонка|созвон|созвона|ивент|ивента|фото|чат|гость|лично|сама?|"
                     r"аня|ани|рита|риты|мила|арина|мехико|crm)\b")


def _rep(en: str) -> str:
    return en.replace("\\", "\\\\")


_protegidas = sorted((p for p in _TEXTOS if _CORTAS.search(p[0])), key=lambda p: len(p[0]), reverse=True)

REGLAS: list[tuple[str, str]] = (
    _REGLAS_ORDEN
    + [(re.escape(ru), _rep(en)) for ru, en in _protegidas]
    + _REGLAS_CONTEXTO
)

PARES: list[tuple[str, str]] = [p for p in _TEXTOS if not _CORTAS.search(p[0])]
