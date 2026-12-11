"""Стадии воронки: единый источник кодов и их русских названий (для TG/мини-аппа).

funnel_stage в БД хранит КОД. Здесь маппинг код→название и правила фоллоу-апов.
Каждая смена стадии пишется в funnel_events (см. db.set_funnel_stage).
"""
from __future__ import annotations

from filters import MAX_AGE, MIN_AGE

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


def en_lista_espera(lead: dict) -> bool:
    """Лид в листе ожидания следующего ивента: бот сказал «te apunto para el siguiente evento y te aviso» (сделка
    «Ивент» в «Следующий ивент» — en_espera из db.due_followups, или флаг rag_estado.espera_siguiente_evento).
    Такого догонами не гоним (2026-12-11): ждет следующего ивента, его новое сообщение снова взведет таймер."""
    if lead.get("en_espera"):
        return True
    estado = lead.get("rag_estado")
    return isinstance(estado, dict) and estado.get("espera_siguiente_evento") is True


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
    - лист ожидания следующего ивента → None (en_lista_espera, 2026-12-11)
    """
    if en_lista_espera(lead):
        return None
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

# ── Догоны для лидов из Telegram (режим agent, 2026-11-28) ──
# Старый выбор (followup_scenario_for) писали под WhatsApp: «анкета» там = имя + почта. В Telegram имя есть почти у
# всех, и почти всем ушло бы «me faltan un par de datos». Здесь — по данным, которые бот реально спрашивает
# (холост, возраст, профессия), фото и звонку. Тексты — её стиль: коротко, один смайлик, один вопрос, без «me avisas».
DATOS_TG = ("is_single", "age", "profession")
FU_DATOS_EVENTO = "Hola [имя]! 🤍 para invitarte al evento me faltan solo un par de datos tuyos, me los pasas?"
FU_FOTOS = "Hola [имя]! 🤍 solo me faltan tus fotos para seguir, me mandas 2 o 3 por aquí?"
FU_LLAMADA = ("Hola [имя]! 🤍 ya tengo todo de tu parte. agendamos una videollamada? así te cuento cómo funciona "
              "y empiezo a buscar mujeres que encajen contigo")
FU_LLAMADA_EVENTO = ("Hola [имя]! 🤍 ya tengo todo de tu parte. hacemos una videollamada breve antes del evento? "
                     "son unos 15 minutos")
# Узнал цену ивента и замолчал — из её текстов про ивент (№52 «cupo limitado», №54 «todavía estás a tiempo», №57
# «cada evento es diferente, con nuevas invitadas»), владелица 2026-11-28: «чуть более продающе» — «да».
# Агентству (и не определился) — №59 в базе, её догон «perfiles de nuevas mujeres» (scripts/patch_followup59_2026_11_28).
FU_PRECIO_EVENTO = ("Hola [имя]! 🤍 cada evento es diferente, con nuevas invitadas, y el cupo es limitado. "
                    "todavía estás a tiempo de apartar tu lugar")


def followup_tg(lead: dict) -> int | str | None:
    """Какой догон слать лиду из Telegram: номер сценария из базы (int), текст (str) или None (не догоняем).

    - звонок назначен → None (утром в день звонка — её напоминание с кнопками)
    - данных нет совсем → №36 «sigues soltero y buscando algo serio?» + мягкий отказ
    - часть данных → №32 «me faltan un par de datos» (лиду ивента — свой текст про ивент)
    - данные есть, фото нет → «solo me faltan tus fotos»
    - данные и фото есть, звонка нет → «agendamos una videollamada?» (лиду ивента — короткий звонок перед ивентом)
    - узнал цену (pitched) → ивент: «cada evento es diferente… todavía estás a tiempo»; иначе №59 (её «perfiles
      de nuevas mujeres… video llamada»)
    - лист ожидания следующего ивента («no puedo» → «te apunto para el siguiente evento») → None: «todavía estás a
      tiempo de apartar tu lugar» ему — противоречие (en_lista_espera, 2026-12-11)"""
    if en_lista_espera(lead):
        return None
    if lead.get("funnel_stage") == "videocall_set" or lead.get("videocall_at") or lead.get("videocall_event_id"):
        return None
    if lead.get("is_single") is False:
        return None
    age = lead.get("age")
    if isinstance(age, int) and not (MIN_AGE <= age <= MAX_AGE):
        return None   # возраст вне 28-76: бот такому молчит, звать на звонок нельзя
    falta = [f for f in DATOS_TG if lead.get(f) in (None, "")]
    evento = lead.get("interest") == "event"
    if len(falta) == len(DATOS_TG):
        return 36
    if falta:
        return FU_DATOS_EVENTO if evento else 32
    if not lead.get("photo_received"):
        return FU_FOTOS
    if lead.get("funnel_stage") == "pitched":
        return FU_PRECIO_EVENTO if evento else 59
    return FU_LLAMADA_EVENTO if evento else FU_LLAMADA


# Напоминания об ивенте НЕ шлём тем, кто уже в этих стадиях (отказ/не подошёл/«no me interesa»).
# nurture (2026-12-11): ставят сценарии №10/№17 («no me interesa», низкий доход) и «suerte» — ссылку на билет и фото
# такому не шлем. Лист ожидания следующего ивента (сделка deferred) — отдельно, в db.event_recipients.
EVENT_REMINDER_EXCLUDE_STAGES: tuple[str, ...] = ("lost", "rejected", "nurture")


def stage_label(code: str | None) -> str:
    """Название стадии по коду. Неизвестный/пустой код → название дефолтной стадии."""
    if not code:
        return FUNNEL_STAGES[DEFAULT_STAGE]
    return FUNNEL_STAGES.get(code, FUNNEL_STAGES[DEFAULT_STAGE])
