"""Английский для утренних сводок (digest.py → escalation.send_personal): план на день, итоги вчера, отчет за месяц.

Других модулей, которые шлют команде через send_personal, нет (grep 2026-12-10) — здесь только digest.py.
Имена лидов, названия задач (их пишут руками) и свои подписи ссылок из CRM — как есть, словарем не переводятся.
"""
from __future__ import annotations

MES = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
       "декабря")
MES_NOM = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь",
           "декабрь")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")

REGLAS: list[tuple[str, str]] = [
    # «Сегодня: звонков 1, просроченных задач 2, ждут ответа 3» — по-английски число впереди и с правильным plural
    (r"(Сегодня: )звонков 1\b", r"\g<1>1 call"),
    (r"(Сегодня: )звонков (\d+)", r"\g<1>\2 calls"),
    (r"(, )просроченных задач 1\b", r"\g<1>1 overdue task"),
    (r"(, )просроченных задач (\d+)", r"\g<1>\2 overdue tasks"),
    (r"(, )ждут ответа 1\b", r"\g<1>1 lead waiting for a reply"),
    (r"(, )ждут ответа (\d+)", r"\g<1>\2 leads waiting for a reply"),
    # просроченная задача: «(с 30 ноября)» → «(since November 30)»; дату переводит правило ниже
    (r"\(с (\d{1,2} [а-я]+|[A-Z][a-z]+ \d{1,2})\)", r"(since \1)"),       # только дата (ревью: «(с подтверждением)» не трогать)
    # «Купили: агентство 1, ивент 2»
    (r"\bагентство (\d+)", r"personalized matchmaking \1"),
    (r"\bивент (\d+)", r"event \1"),
    # «1,000 песо»
    (r"(\d) песо\b", r"\1 pesos"),
    # звонок без имени лида: «10:00 лид»
    (r"(?m)^(\d{1,2}:\d{2}) лид$", r"\1 lead"),
    # подписи ссылок по умолчанию (lead_links.DEFAULTS) в «Откуда пришли» / «Лучшие источники»
    (r"\bСайт\b", "Website"),
    (r"\bРеклама\b", "Ads"),
    (r"\bРекомендация\b", "Referral"),
]
# «3 декабря» → «December 3»; «Отчет за декабрь готов» → «Report for December is ready»
REGLAS += [(rf"\b(\d{{1,2}}) {ru}\b", rf"{en} \1") for ru, en in zip(MES, MONTHS)]
REGLAS += [(rf"Отчет за {ru} готов", f"Report for {en} is ready") for ru, en in zip(MES_NOM, MONTHS)]

PARES: list[tuple[str, str]] = [
    # план на день (person_text)
    ("Аня, доброе утро!", "Anya, good morning!"),
    ("Рита, доброе утро!", "Rita, good morning!"),
    ("Арина, доброе утро!", "Arina, good morning!"),
    ("Мила, доброе утро!", "Mila, good morning!"),
    ("доброе утро!", "good morning!"),
    ("План на ", "Plan for "),
    ("📞 Звонки: ", "📞 Calls: "),
    ("✅ Задачи на сегодня: ", "✅ Tasks for today: "),
    ("⏰ Просрочено: ", "⏰ Overdue: "),
    ("💬 Ждут твоего ответа: ", "💬 Waiting for your reply: "),
    ("📸 Ждут проверки фото или Instagram: ", "📸 Photos or Instagram to check: "),
    # итоги вчера (owner_text) и за месяц (month_text)
    ("📊 Итоги за ", "📊 Summary for "),
    ("Новых лидов: ", "New leads: "),
    ("Звонков было: ", "Calls held: "),
    ("Купили: ", "Purchases: "),
    ("Пришло денег: ", "Money received: "),
    ("Откуда пришли: ", "Came from: "),
    ("без ссылки", "no link"),
    ("Instagram Ани", "Anya's Instagram"),
    ("Сегодня: ", "Today: "),
    ("Лучшие источники: ", "Top sources: "),
    ("Весь отчет: ", "Full report: "),
]
