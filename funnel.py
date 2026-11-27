"""Стадии воронки: единый источник кодов и их русских названий (для TG/мини-аппа).

funnel_stage в БД хранит КОД. Здесь маппинг код→название и правила фоллоу-апов.
Каждая смена стадии пишется в funnel_events (см. db.set_funnel_stage).
"""
from __future__ import annotations

# Код стадии → человекочитаемое название (RU).
FUNNEL_STAGES: dict[str, str] = {
    # активные
    "new": "Новый",
    # названия с точки зрения лида, одним стилем (владелица 2026-11-27: «понятные названия»)
    "qualifying": "Общаемся",
    "photo_pending": "Ждём фото",
    "qualified": "Подходит",
    "pitched": "Узнал цену",
    "videocall_set": "Созвон назначен",
    # клиенты
    "client_agency": "Клиент агентства",      # платит за персональный сервис (тариф — на звонке у Ани)
    "event_attended": "Купил билет",          # купил билет на конкретный ивент
    # не сложилось
    "rejected": "Не подошёл",
    "lost": "Не купил",   # владелица 2026-11-26: «Купил / Не купил» вместо «проигрыш»
    "nurture": "Лист ожидания",
}

DEFAULT_STAGE = "new"

# Стадии, для которых НЕ ставим next_followup_at (не догоняем фоллоу-апами).
NO_FOLLOWUP_STAGES: frozenset[str] = frozenset({
    "lost", "rejected", "nurture",
    "client_agency", "event_attended",
})

# Активные стадии — лид ещё в работе (не клиент, не отказ). Для /leads менеджер-бота.
ACTIVE_STAGES: tuple[str, ...] = (
    "new", "qualifying", "photo_pending", "qualified", "pitched", "videocall_set",
)

# Первый догон: stage → задержка первого next_followup_at в ЧАСАХ от смены стадии.
# Дальше интервалы задаёт FOLLOWUP_LADDER (планировщик — scheduler.py, блок 13).
FOLLOWUP_FIRST_DELAY_HOURS: dict[str, int] = {
    # ранние стадии — контакт свежий, пингуем скорее
    "new": 48,             # написал, не втянулся: +2 дня
    "qualifying": 24,      # общались, замолк: +1 день
    "photo_pending": 24,   # не прислал фото: +1 день
    # поздние стадии
    "qualified": 48,       # замолчал после проверки: +2 дня
    "pitched": 48,         # думает над ценой: +2 дня
    "videocall_set": 24,   # записан, но не пришёл: +1 день
}


# Интервалы между догонами (дни до следующего next_followup_at), по номеру попытки.
# Индекс = followup_sent_count (0 → после 1-й попытки ждём 5 дней и т.д.). None → стоп.
# Первый next_followup_at ставится при смене стадии из FOLLOWUP_FIRST_DELAY_HOURS.
# КАКОЙ сценарий слать выбирает followup_scenario_for(lead) по стадии/анкете (не по позиции).
FOLLOWUP_INTERVALS: tuple[int | None, ...] = (5, 10, None)
MAX_FOLLOWUPS = len(FOLLOWUP_INTERVALS)

# Поля анкеты-перед-звонком (не путать с полной анкетой) — по ним понимаем, начата/готова
# ли она, чтобы выбрать правильный догон. ИЗМЕНЕНО (2026-08-15, меньше вопросов до звонка):
# раньше сюда входили date_of_birth/country/desired_partner_age — их перенесли на ПОСЛЕ
# записи (см. anna_prompt_v5.md), они больше не блокируют переход к агендару, поэтому здесь
# остались только name+email (единственное, что реально нужно ДО звонка).
ANKETA_CORE_FIELDS = ("name", "email")


def anketa_complete(lead: dict) -> bool:
    """Все ключевые анкетные поля собраны (name+email — lo mínimo antes de agendar)."""
    return all(lead.get(f) for f in ANKETA_CORE_FIELDS)


def anketa_ready_to_save(lead: dict) -> bool:
    """Listo para escribir la fila en el Sheet «Solicitudes» — no solo name+email

    (eso pasa YA antes de agendar, demasiado pronto: country/city/desired_partner_age
    todavía no existen), sino también que la videollamada YA se agendó (funnel_stage
    'videocall_set') — así la fila tiene la mejor chance de llevar también esos datos,
    que se piden justo al confirmarse la cita (ver anna_prompt_v5.md). NO se vuelve a
    escribir después aunque lleguen más datos (dedup anketa_saved, ver actions.py) —
    por eso importa escribir en el checkpoint más completo posible, no en el primero."""
    return anketa_complete(lead) and lead.get("funnel_stage") == "videocall_set"


def followup_scenario_for(lead: dict) -> int | None:
    """Какой сценарий-догон слать по состоянию лида (стадийная логика, не слепая лестница).

    None → не догоняем этим механизмом (звонок назначен — напоминает #49).
    - старый контакт (tag 'old_base') → #38 (сегмент ПУСТ сейчас — фактически не сработает)
    - звонок назначен (videocall_set) → None
    - анкета готова, звонок не назначен → #33 «agendemos la videollamada»
    - анкета начата, но не полна → #32 «faltan un par de datos»
    - уже видел pitch (qualified/pitched), анкета не начата → #59 «sigo aquí, dudas?»
      (НЕ #36 — там переспрашивается «sigues soltero?», а это уже известно и прозвучало
      бы как будто бот не слушал; найдено 2026-08-06)
    - ранний молчун (new/qualifying/photo_pending — ещё НЕ прошёл квалификацию) → #36
      «sigues soltero y buscando algo serio?» + мягкий опт-аут — тут это уместно, это
      реально то, что ещё не выяснили
    """
    if "old_base" in (lead.get("tags") or []):
        return 38
    if lead.get("funnel_stage") == "videocall_set":
        return None
    if anketa_complete(lead):
        return 33
    if any(lead.get(f) for f in ANKETA_CORE_FIELDS):
        return 32
    if lead.get("funnel_stage") in ("qualified", "pitched"):
        return 59
    return 36

# Напоминания об ивенте НЕ шлём тем, кто уже в этих стадиях (отказ/не подошёл).
EVENT_REMINDER_EXCLUDE_STAGES: tuple[str, ...] = ("lost", "rejected")


def stage_label(code: str | None) -> str:
    """Название стадии по коду. Неизвестный/пустой код → название дефолтной стадии."""
    if not code:
        return FUNNEL_STAGES[DEFAULT_STAGE]
    return FUNNEL_STAGES.get(code, FUNNEL_STAGES[DEFAULT_STAGE])
