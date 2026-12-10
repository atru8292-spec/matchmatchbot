"""Английский для причин и пометок, которые ДРУГИЕ модули передают в алерты escalation.py (Рита читает по-английски).

Что здесь (grep вызовов escalation.notify_* вне tests/, 2026-12-10):
  - причины молчания режима rag: ai_conversation._silent(...) / rag._silent(...) в ai_conversation.py, agente.py,
    agente_tools.py (+ agente.peligro, agente_tools.situacion_silencio, situaciones.no_es_lead, проверки check_reply,
    motivo_tecnico) — уходят в notify_bot_silent через ai_conversation.silent_alert (с заглавной буквы!) или как есть
    («Режим rag [вне базы]: …») в notify_escalation;
  - фразы silent_alert: _KIND_PREFIX, _ALERT_CAUSES, UNVERIFIED, FAILURE;
  - причины из main.py (notify_escalation / notify_block / notify_photo_review / notify_bot_silent), agenda.ALERTA_*,
    причины блока filters.decide, описание чека pago_recibo (notify_payment detalle), итог разбора calls.OUTCOME_RU,
    названия сценариев (db.get_scenario_title → notify_escalation / notify_block; список из scenarios_49_final.json
    и scripts/patch_funnel_texts_2026_07.py).
Не здесь: постоянный текст escalation.py (textos_en/escalation.py: стадии, «ведёт Рита», языки), digest, manager_bot.

Причина в silent_alert идёт с заглавной буквы, сырая (в notify_escalation) — со строчной: для фраз со строчной буквы
вариант с заглавной добавляется сам (_variantes). Фразы с короткими словами (лид, звонок, фото, Аня…) — в REGLAS
точным текстом, от длинных к коротким: так чужие регулярки на одиночные слова их не испортят (как в escalation).
"""
from __future__ import annotations

import re

# ===== Фразы целиком и постоянные куски f-строк (как в коде) =====
_FRASES: list[tuple[str, str]] = [
    # --- ai_conversation: метки вида молчания (_KIND_TAG) и сырой префикс «Режим rag …: » ---
    ("Режим rag [техническая ошибка]: ", "Bot [technical error]: "),
    ("Режим rag [проверка не пройдена]: ", "Bot [failed check]: "),
    ("Режим rag [вне базы]: ", "Bot [not in the knowledge base]: "),
    ("Режим rag [не прошёл анкету]: ", "Bot [didn't pass screening]: "),
    ("Режим rag: ", "Bot: "),
    # --- silent_alert: начало «Причина: …» (_KIND_PREFIX) ---
    ("Техническая ошибка: ", "Technical error: "),
    ("Проверка не пройдена: ", "Failed check: "),
    ("Вопрос вне базы: ", "Question not in the knowledge base: "),
    ("Лид не прошёл первый вопрос: ", "Lead didn't pass the first question: "),
    ("Техническая ошибка", "Technical error"),
    ("Проверка не пройдена", "Failed check"),
    ("Вопрос вне базы", "Question not in the knowledge base"),
    ("Лид не прошёл первый вопрос", "Lead didn't pass the first question"),
    ("[техническая ошибка]", "[technical error]"),
    ("[проверка не пройдена]", "[failed check]"),
    ("[вне базы]", "[not in the knowledge base]"),
    ("[не прошёл анкету]", "[didn't pass screening]"),
    (". Повторы и запасная модель не помогли, лид ничего не получил",
     ". Retries and the backup AI didn't help, the lead got nothing"),
    # --- silent_alert: готовые фразы (UNVERIFIED, FAILURE, _ALERT_CAUSES) ---
    ("Бот не нашел подтвержденного ответа и ничего не отправил, чтобы не соврать",
     "The bot found no confirmed answer and sent nothing, so as not to say something untrue"),
    ("Не получилось составить ответ, лид ничего не получил", "Couldn't put a reply together, the lead got nothing"),
    ("Деловое предложение: сотрудничество, реклама или партнёрство, ответь сама",
     "Business offer: collaboration, advertising or partnership, reply yourself"),
    ("Лид спрашивает о том, что ты обещала ему лично, а в базе этого нет",
     "The lead asks about something you promised him personally, and it's not in the knowledge base"),
    ("Лид спрашивает про скидку, способ оплаты или возврат, это решаешь ты",
     "The lead asks about a discount, payment method or refund, that's your call"),
    ("Лид хочет билет, но не прислал фото после двух просьб",
     "The lead wants a ticket but didn't send a photo after two requests"),
    ("Лид третий раз подряд пишет не по теме", "The lead is off topic for the third time in a row"),
    ("Лид спрашивает, когда заканчивается ивент, а этого нет в базе",
     "The lead asks when the event ends, and that's not in the knowledge base"),
    ("Оплата, способ: лид спрашивает про перевод, депозит, Oxxo или рассрочку, это решаешь ты",
     "Payment method: the lead asks about a bank transfer, deposit, Oxxo or installments, that's your call"),
    ("Не наш лид (женщина, спам или автоответ другого бизнеса): бот не отвечает, повторов алерта не будет",
     "Not our lead (a woman, spam or another business's auto-reply): the bot doesn't reply, this alert won't repeat"),
    ("Сексуальное или навязчивое сообщение, ответь сама или заблокируй",
     "Sexual or pushy message, reply yourself or block him"),
    ("Лид просит контакт конкретной девушки", "The lead asks for a specific woman's contact"),
    ("Фактура, IVA, договор или паспорт: это решаешь ты", "Invoice (factura), IVA, contract or passport: that's your call"),
    ("Лид спрашивает про отели, рестораны или советы по городу",
     "The lead asks about hotels, restaurants or tips for the city"),
    ("Лид второй раз зовёт тебя на свидание или встретиться, ответь сама",
     "The lead asks you out or to meet for the second time, reply yourself"),
    ("Лид второй раз говорит, что дорого (по цене), реши сама",
     "The lead says it's too expensive for the second time, decide yourself"),
    ("На этот вопрос в базе нет ответа", "There's no answer to this question in the knowledge base"),
    ("Это вопрос, который по правилам решаешь ты", "By the rules, this question is your call"),
    ("Бот исчерпал дневной лимит расходов и сегодня больше не отвечает",
     "The bot used up its daily spending limit and won't reply anymore today"),

    # --- причины _silent (ai_conversation.py, agente.py, agente_tools.py) ---
    ("лид второй раз спрашивает цену услуги — ответь сама",
     "lead asks the personalized matchmaking price for the second time — reply yourself"),
    ("лид второй раз говорит, что услуга дорогая — реши сама",
     "lead says personalized matchmaking is too expensive for the second time — decide yourself"),
    ("лид второй раз возражает по цене — реши сама", "lead objects to the price for the second time — decide yourself"),
    ("прямой вопрос «ты бот?» — ответь сама", "direct question «are you a bot?» — reply yourself"),
    ("жалоба, недовольство или юридический вопрос — ответь сама",
     "complaint, dissatisfaction or a legal question — reply yourself"),
    ("лид просит удалить своё фото — ответь сама", "lead asks to delete his photo — reply yourself"),
    ("гарантии, число знакомств или сроки — у Ани пока нет ответа, ответь сама",
     "guarantees, number of introductions or timelines — Anya has no answer for this yet, reply yourself"),
    ("контракт, документы, оплата или пакеты услуги — ведёшь только ты",
     "contract, documents, payment or personalized matchmaking packages — only you handle this"),
    ("оплата, способ: лид спрашивает про перевод, депозит, Oxxo или рассрочку",
     "payment method: lead asks about a bank transfer, deposit, Oxxo or installments"),
    ("лид хочет оплатить переводом, нужны реквизиты", "lead wants to pay by bank transfer, needs the bank details"),
    ("скидка, способ оплаты или возврат (решение владелицы)", "discount, payment method or refund (owner's decision)"),
    ("лид спрашивает про места", "lead asks about available spots"),
    ("нет данных в базе знаний: ", "no info in the knowledge base: "),
    ("нет данных в базе знаний", "no info in the knowledge base"),
    ("Лид без фото хочет билет, реши сама (две просьбы прислать фото без ответа)",
     "Lead without a photo wants a ticket, decide yourself (asked twice for a photo, no reply)"),
    ("модель решила передать Ане", "the AI decided to pass this to Anya"),
    ("политика молчания по найденной записи", "stay-silent rule of the matched entry"),
    ("политика молчания (", "stay-silent rule ("),
    ("лид третий раз подряд не по теме", "lead is off topic for the third time in a row"),
    ("нет данных в базе (модель ответила отпиской)", "no info in the knowledge base (the AI gave a non-answer)"),
    ("спросил время окончания — в базе его нет", "asked when it ends — it's not in the knowledge base"),
    ("policy_anya_promise: лид спрашивает о том, что обещала Аня, в базе этого нет — реши сама (",
     "policy_anya_promise: lead asks about something Anya promised, it's not in the knowledge base — decide yourself ("),
    ("повтор уже сказанного", "repeats what was already said"),
    ("лид в третий раз спрашивает одно и то же (", "lead asks the same thing for the third time ("),
    ("лид не дал имя и почту для звонка: «", "lead didn't give a name and email for the call: «"),
    ("лид не прошёл первый вопрос: «", "lead didn't pass the first question: «"),
    ("лид снова просит звонок, ", "lead asks for a call again, "),
    (" не заполнена и уже спрошена — ответь сама", " is missing and was already asked for — reply yourself"),
    ("низкооплачиваемая профессия (", "low-paid profession ("),
    ("модель: ", "AI: "),
    ("тема для Ани", "a topic for Anya"),
    ("агент: ", "agent: "),
    ("бот передал тебе: ", "the bot handed this to you: "),
    ("токен не подставился (", "placeholder not filled in ("),
    ("пузырь не отрисовался, токены ", "a message didn't render, placeholders "),
    ("дневной лимит расхода OpenAI исчерпан ($", "daily OpenAI spending limit reached ($"),
    ("техническая ошибка: ", "technical error: "),
    ("проверяющая модель недоступна — ", "the checking AI is unavailable — "),
    # хвосты f-строк «… ({x}) — ответь сама», ««{x}» — ответь сама» и общий «— ответь сама»
    (") — ответь сама", ") — reply yourself"),
    ("» — ответь сама", "» — reply yourself"),
    (" — ответь сама", " — reply yourself"),
    (" — реши сама", " — decide yourself"),
    # темы повторного вопроса и «нет в базе» (ai_conversation._FUERA_DE_BASE, _repite)
    ("зачем звонок", "why the call"),
    ("тот же вопрос", "the same question"),
    ("как работает", "how it works"),
    ("реально ли это / не обман", "is it real / not a scam"),
    ("отбор гостей", "guest selection"),
    ("остались ли места", "are there spots left"),
    # проверки ответа (check_reply, generate_reply): MONEY_REASON, ETIQUETA_REASON, fallo
    ("сумма или валюта в ответе (цена услуги не называется)",
     "amount or currency in the reply (the personalized matchmaking price isn't given)"),
    ("в ответе осталась метка [..]", "a [..] placeholder was left in the reply"),
    ("ответ уклончивый — не отвечает на вопрос лида", "evasive reply — doesn't answer the lead's question"),
    ("утверждения без источника: ", "claims without a source: "),
    ("числа без источника: ", "numbers without a source: "),
    ("в ответе 5,500", "5,500 in the reply"),
    ("ссылка не из базы: ", "link not from the knowledge base: "),
    ("ник не из базы: ", "handle not from the knowledge base: "),
    ("обещание результата или гарантия", "a promise of results or a guarantee"),
    ("после проверок ответ пустой", "reply is empty after the checks"),
    # технический сбой (motivo_tecnico, TechFailure)
    ("OpenAI не ответил вовремя (таймаут)", "OpenAI didn't respond in time (timeout)"),
    ("у OpenAI кончились деньги на счёте — пополни баланс", "the OpenAI account is out of money — top up the balance"),
    ("OpenAI ограничил запросы (лимит, 429)", "OpenAI is limiting requests (rate limit, 429)"),
    ("у OpenAI сбой на сервере (", "OpenAI server error ("),
    ("OpenAI не принял ключ (", "OpenAI didn't accept the API key ("),
    ("OpenAI отклонил запрос (", "OpenAI rejected the request ("),
    ("нет связи с OpenAI", "no connection to OpenAI"),
    ("модель вернула битый ответ (не JSON)", "the AI returned a broken reply (not JSON)"),
    ("непредвиденная ошибка (", "unexpected error ("),
    ("OpenAI не ответил", "OpenAI didn't respond"),
    # agente.peligro
    ("лид спрашивает, бот ли это", "lead asks if this is a bot"),
    ("жалоба или юридическое", "complaint or legal issue"),
    ("просит удалить фото", "asks to delete his photo"),
    ("гарантии, число знакомств, сроки или «если никто не понравится»",
     "guarantees, number of introductions, timelines or «what if I don't like anyone»"),
    ("Деловое предложение (сотрудничество, реклама, партнёрство)",
     "Business offer (collaboration, advertising, partnership)"),
    ("контракт, документы, пакеты или оплата частями", "contract, documents, packages or paying in installments"),
    ("оплата, способ: перевод, депозит, Oxxo или рассрочка", "payment method: bank transfer, deposit, Oxxo or installments"),
    ("оплата услуги", "payment for personalized matchmaking"),
    # agente_tools.situacion_silencio + situaciones.no_es_lead
    ("не наш лид: ", "not our lead: "),
    ("автоответ другого бизнеса", "auto-reply from another business"),
    ("реклама или спам", "ads or spam"),
    ("пишет женщина", "a woman is writing"),
    ("сексуальное или навязчивое сообщение", "sexual or pushy message"),
    ("просит контакт конкретной девушки", "asks for a specific woman's contact"),
    ("фактура, IVA, договор или паспорт", "invoice (factura), IVA, contract or passport"),
    ("оплата, способ: частями, депозит или позже", "payment method: installments, deposit or later"),
    ("отели, рестораны или советы по городу", "hotels, restaurants or tips for the city"),
    ("второй раз зовёт Аню на свидание или встретиться", "asks Anya out or to meet for the second time"),

    # --- main.py: причины в notify_escalation / notify_block / notify_photo_review / notify_bot_silent ---
    ("Фото с вопросом про оплату, скидку или возврат — ответь сама",
     "Photo with a question about payment, a discount or a refund — reply yourself"),
    ("лид пишет, а фото все еще ждет решения: «", "lead is writing, but his photo is still waiting for a decision: «"),
    ("Много фото подряд — проверь вручную", "Lots of photos in a row — check manually"),
    ("неприемлемое фото", "inappropriate photo"),
    ("заблокирован по сценарию", "blocked by a scenario"),
    ("Похоже на клиента агентства — бот промолчал", "Looks like an agency client — the bot stayed silent"),
    ("Бот записал лида на звонок (", "The bot booked the lead for a call ("),
    ("), но подтверждение не ушло: чат уже у тебя", "), but the confirmation wasn't sent: the chat is already yours"),
    ("Нужна твоя помощь", "Your help is needed"),
    ("Автозапись звонка не удалась — назначь время вручную", "Automatic call booking failed — set the time manually"),
    ("Не получилось отправить ответ, проверь переписку и ответь сам",
     "Couldn't send the reply, check the chat and reply yourself"),
    ("неизвестный вердикт: ", "unknown verdict: "),               # vision.py (фото на ручной проверке)
    ("[фото]", "[photo]"),                                         # main: причина Vision по умолчанию
    # agenda.py: ALERTA_* (notify_agenda_alerta, notify_escalation), склеиваются через «; »
    ("звонок перед ивентом: окна Риты в мини-CRM не заданы, взяла окна Ани, проверь слот",
     "call before the event: Rita's time slots aren't set in the mini CRM, I used Anya's, check the slot"),
    ("календарь не прочитался, проверь слот вручную", "couldn't read the calendar, check the slot manually"),
    ("окна в мини-CRM не заданы, взяла окна Ани по умолчанию 07:00–16:00, проверь слот",
     "time slots aren't set in the mini CRM, I used Anya's default 07:00–16:00, check the slot"),
    ("Google не записал, назначь время сама", "Google didn't save it, set the time yourself"),
    # filters.decide: причины блока (notify_block) и отказа
    ("Ищет интим-услуги", "Looking for sexual services"),
    ("Агрессивное поведение", "Aggressive behavior"),
    ("Не холост", "Not single"),
    # main.py + pago_recibo: что прислал лид вместе с оплатой (notify_payment detalle)
    ("Прислал документ, фото без текста после ссылки на билет",
     "Sent a document and a photo with no text after the ticket link"),
    ("Прислал документ без текста после ссылки на билет", "Sent a document with no text after the ticket link"),
    ("Прислал фото без текста после ссылки на билет", "Sent a photo with no text after the ticket link"),
    ("Прислал документ, фото: «", "Sent a document and a photo: «"),
    ("Прислал документ: «", "Sent a document: «"),
    ("Прислал фото: «", "Sent a photo: «"),
    ("Пишет: «", "Writes: «"),
    ("Вместе с сообщением прислал: документ, фото", "Sent with the message: a document and a photo"),
    ("Вместе с сообщением прислал: документ", "Sent with the message: a document"),
    ("Вместе с сообщением прислал: фото", "Sent with the message: a photo"),
]

# Названия сценариев (db.get_scenario_title): reason в notify_escalation / notify_block. В проде их правят патчами —
# новых названий тут нет, пока их не допишут (в лог «перевод: нет в словаре»).
_TITULOS: list[tuple[str, str]] = [
    ("Лид написал первый раз", "Lead wrote for the first time"),
    ("Лид сразу спрашивает про ивент", "Lead asks about the event right away"),
    ("Лид хочет знакомиться со славянками", "Lead wants to meet Slavic women"),
    ("Лид ответил что холост", "Lead said he's single"),
    ("Лид прошёл фильтры", "Lead passed the filters"),
    ("Главное предложение (фото норм)", "Main offer (photo OK)"),
    ("Лиду меньше 28", "Lead is under 28"),
    ("Лиду больше 65", "Lead is over 65"),
    ("Лиду больше 76", "Lead is over 76"),
    # есть только в прод-БД (сверено 2026-12-10)
    ("День до ивента: напоминание", "Day before the event: reminder"),
    ("Подробнее про ивент / цена", "Event details / price"),
    ("Детали ивента без цены (холодному)", "Event details without price (cold lead)"),
    ("Лид предлагает конкретное время для звонка", "Lead suggests a specific time for the call"),
    ("День ивента: напоминание неоплатившим (со ссылкой)", "Event day: reminder to those who haven't paid (with link)"),
    ("Лид молчит после pitch (ещё без анкеты)", "Lead silent after the pitch (no questionnaire yet)"),
    ("Лид не холост", "Lead isn't single"),
    ("Низкий доход", "Low income"),
    ("Фото плохого качества", "Low-quality photo"),
    ("Фото неприемлемое", "Inappropriate photo"),
    ("Не хочет давать фото", "Doesn't want to send a photo"),
    ("Лид заинтересован в membership", "Lead is interested in membership"),
    ("Лид хочет только ивент, без подписки", "Lead wants only the event, no subscription"),
    ("1400 это дорого", "1400 is too expensive"),
    ("Не интересно ни то ни другое", "Not interested in either"),
    ("Лид не из Мексики", "Lead isn't from Mexico"),
    ("А как это работает?", "How does it work?"),
    ("Сколько у тебя девушек?", "How many women do you have?"),
    ("Как платить?", "How do I pay?"),
    ("Это безопасно? Не развод?", "Is it safe? Not a scam?"),
    ("Check-in утром после ивента", "Check-in the morning after the event"),
    ("Лиду понравилось на ивенте", "Lead liked the event"),
    ("Лиду не понравилось на ивенте", "Lead didn't like the event"),
    ("Хочу контакт девушки с ивента", "Wants the contact of a woman from the event"),
    ("Хочу что-то лёгкое, без обязательств", "Wants something casual, no commitment"),
    ("Лид прямо просит escort", "Lead directly asks for an escort"),
    ("Хамство, оскорбления", "Rudeness, insults"),
    ("Можно ивенты по субботам?", "Can events be on Saturdays?"),
    ("Можно ивенты в другом городе?", "Can events be in another city?"),
    ("Лид не заполнил форму за 24 часа", "Lead didn't fill in the form within 24 hours"),
    ("Лид молчит 72 часа после формы", "Lead silent for 72 hours after the form"),
    ("Не получил письмо подтверждения", "Didn't get the confirmation email"),
    ("Лид прислал голосовое или видео", "Lead sent a voice message or video"),
    ("Лид молчит 48 часов после qualify", "Lead silent for 48 hours after qualifying"),
    ("Знакомый или текущий клиент агентства", "Acquaintance or current agency client"),
    ("Рассылка по старой базе", "Broadcast to the old contact list"),
    ("Дай скидку", "Asks for a discount"),
    ("Ты бот?", "Are you a bot?"),
    ("Можно привести друга?", "Can I bring a friend?"),
    ("Хочу вернуть деньги", "Wants a refund"),
    ("Дай подумать", "Let me think about it"),
    ("Когда следующий ивент?", "When is the next event?"),
    ("А обязательно видеозвонок?", "Is a video call required?"),
    ("Какие у тебя девушки?", "What kind of women do you have?"),
    ("День ивента: напоминание и инструкции", "Event day: reminder and instructions"),
    ("Не могу прийти на ивент", "Can't come to the event"),
    ("Подтверждение звонка за 2 часа", "Call confirmation 2 hours before"),
    ("Оплата Oxxo/Walmart/перевод", "Payment via Oxxo/Walmart/bank transfer"),
    ("Почему подорожало", "Why did the price go up"),
    ("Те же девушки, что в прошлый раз?", "Same women as last time?"),
    ("Подтверждение купленного билета", "Confirmation of a purchased ticket"),
]

# ===== Одиночные слова — только по месту (REGLAS) =====
_REGLAS_CONTEXTO: list[tuple[str, str]] = [
    # темы-одно-слово в «… одно и то же (безопасность)» и «нет данных в базе знаний: отзывы»
    (r"(?<=одно и то же \()безопасность(?=\))|(?<=базе знаний: )безопасность\b", "safety"),
    (r"(?<=одно и то же \()отзывы(?=\))|(?<=базе знаний: )отзывы\b", "reviews"),
    # agente._silencio_calificacion: «лид снова просит звонок, {анкета|фото|фильтр} не заполнена…»
    (r"(?<=просит звонок, )анкета(?= не заполнена)", "the questionnaire"),
    (r"(?<=просит звонок, )фото(?= не заполнена)", "the photo"),
    (r"(?<=просит звонок, )фильтр(?= не заполнена)", "the screening question"),
    # sender.service_text_reason внутри «токен не подставился (…: текст)»
    (r"(?<=не подставился \()плейсхолдер(?=: )", "placeholder"),
    (r"(?<=не подставился \()пометка сценария(?=: )", "scenario marker"),
    (r"(?<=не подставился \()поле модели(?=: )", "AI field"),
    (r"(?<=не подставился \()ошибка(?=: )", "error"),
    (r"(?<=не подставился \()пустышка(?=: )", "empty value"),
    # ai.py: «Режим rag: сбой (ValueError) — ответь сама» (в silent_alert — с заглавной)
    (r"(?<![А-Яа-яЁё])сбой \((\w+)\)", r"failure (\1)"),
    (r"(?<![А-Яа-яЁё])Сбой \((\w+)\)", r"Failure (\1)"),
    # filters.decide: «Возраст 25 вне 28-76»
    (r"(?<![А-Яа-яЁё])Возраст (\d+) вне (\d+)-(\d+)", r"Age \1 outside \2-\3"),
    # calls.OUTCOME_RU в конце строки «Итог по разбору: думает» (notify_call_analysis)
    (r"(?m)(?<=: )купил$", "bought"),
    (r"(?m)(?<=: )не купил$", "didn't buy"),
    (r"(?m)(?<=: )думает$", "thinking"),
    (r"(?m)(?<=: )не пришёл$", "no-show"),
    (r"(?m)(?<=: )перенёс$", "rescheduled"),
]

_CIR_MIN = re.compile(r"[а-яё]")


def _cap(s: str) -> str:
    """Первая буква заглавная (остальное как есть)."""
    return s[:1].upper() + s[1:]


def _variantes(pares: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Фраза со строчной буквы — ещё и с заглавной (silent_alert делает причину с заглавной).
    «лид …» в начале строки правило textos_en/escalation (^лид → lead) меняет раньше наших: ещё и вариант «lead …»."""
    out: list[tuple[str, str]] = []
    for ru, en in pares:
        out.append((ru, en))
        if _CIR_MIN.match(ru[:1]):
            out.append((_cap(ru), _cap(en)))
        if ru.startswith("лид "):
            out.append(("lead " + ru[4:], en))
    return out


# Короткие слова, на которые в других частях есть или будут регулярки: фразы с ними — в REGLAS точным текстом
_CORTAS = re.compile(r"(?i)\b(?:лид\w*|бот\w*|звон\w*|созвон\w*|ивент\w*|фото|чат|гост\w*|лично|сама?|ан[яиеюй]|"
                     r"рит\w*|мил\w*|арин\w*|мехико|crm|реклам\w*|сайт|агентств\w*|холост|возраст|модел\w*)\b")


def _rep(en: str) -> str:
    return en.replace("\\", "\\\\")


_TODAS = _variantes(_FRASES) + _TITULOS
_protegidas = sorted((p for p in _TODAS if _CORTAS.search(p[0])), key=lambda p: len(p[0]), reverse=True)

# сначала слова по месту (им нужен русский контекст вокруг), потом фразы точным текстом
REGLAS: list[tuple[str, str]] = (
    _REGLAS_CONTEXTO
    + [(re.escape(ru), _rep(en)) for ru, en in _protegidas]
)

PARES: list[tuple[str, str]] = [p for p in _TODAS if not _CORTAS.search(p[0])]

# Для тестов: все русские строки словаря (фразы и названия сценариев)
FRASES_RU: tuple[str, ...] = tuple(ru for ru, _ in _TODAS)
