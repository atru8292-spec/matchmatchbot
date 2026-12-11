"""Планировщик (блок 13): почасовой тик.

A) Follow-up молчунов — по next_followup_at, лестница funnel.FOLLOWUP_LADDER (2→5→10 дней,
   макс 3 попытки), тексты из сценариев 36/33/38. Не трогает whitelist/do_not_contact/
   финальные стадии (фильтрует db.due_followups).
B) Напоминания об ивенте — за день (сценарий 50), в день (сценарий 47) и check-in на
   следующее утро (сценарий 23). Адрес/время из app_settings. Идемпотентно (маркер в
   events по дате+типу) — не дублируем при рестарте.
C) Напоминание о видеозвонке за ~2 часа (сценарий 49) — по leads.videocall_at, с окном
   допуска ±30 мин на дискретность почасового тика. Идемпотентно (leads.videocall_reminded_at).

Один in-process asyncio-таск (run_loop) стартует в lifespan, спит TICK_INTERVAL_SEC.
Каждый тик и каждый лид обёрнуты — сбой одного не рушит остальных; сбой тика → notify_error.
"""
from __future__ import annotations

import asyncio
import logging
import re
import random
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import actions
import confirmacion
import db
import escalation
import funnel
import gcal
import interes
import memory
import sender
import servicio
import textos_auto
from config import settings
from phones import canonical_phone

logger = logging.getLogger("matchmatch.scheduler")

TICK_INTERVAL_SEC = 3600  # раз в час
FOLLOWUP_BATCH = 100      # лидов на догон за тик (лимит в день — только для WhatsApp, см. run_followups)
EVENT_REMINDER_BATCH = 30 # получателей напоминаний за тик (антибан порциями)

# Антибан: пауза между ЛИДАМИ внутри тика (не путать с compute_delay между бабблами одного
# лида) — размазать всплеск рассылки. Холодные догоны — дольше, тёплые напоминания — короче.
COLD_LEAD_PAUSE = (30.0, 90.0)   # сек между холодными догонами (#33/#36/#38)
WARM_LEAD_PAUSE = (15.0, 40.0)   # сек между тёплыми напоминаниями (ивент/звонок/check-in)
COLD_COUNTER = "cold_followups"  # ключ суточного счётчика холодных догонов (app_settings)
SCHEDULER_ENABLED_KEY = "scheduler_enabled"  # тумблер авто-рассылок в CRM (app_settings)


async def _lead_pause(bounds: tuple[float, float]) -> None:
    """Антибан-пауза между лидами внутри тика (рандом в диапазоне). Тесты мокают в ноль."""
    await asyncio.sleep(random.uniform(*bounds))

# Ключи app_settings ивента. event_start — время начала из формы CRM (event_time — его зеркало / /set_event).
EVENT_KEYS = ["event_active", "event_date", "event_time", "event_start", "event_address"]
REMIND_1D_SCENARIO = 50       # «завтра ивент»
# За день до ивента тем, кто не купил (владелица 2026-11-29: «сразу ставь ссылку, мы поменяем»): её фразы из №54
# («todavía estás a tiempo de sumarte», «aquí lo reservas») и №57/№52 («cada evento es diferente», «cupo limitado»).
# [event_time] и [event_link] подставляются из раздела «Ивент» в CRM, как в №54.
REMIND_1D_UNPAID = ("Hola! 🤍 mañana es nuestro evento y empieza a las [event_time], todavía estás a tiempo de "
                    "sumarte.\n\nCada evento es diferente, con nuevas invitadas, y el cupo es limitado.\n\n"
                    "Si quieres alcanzar lugar, aquí lo reservas: [event_link]")
REMIND_DAY_SCENARIO = 47      # «сегодня ивент» — Шаблон A (оплатившим, без ссылки)
REMIND_DAY_UNPAID_SCENARIO = 54  # «сегодня ивент» — Шаблон B (неоплатившим, со ссылкой на билет)
CHECKIN_MORNING_SCENARIO = 23  # утренний check-in на следующий день после ивента

# Стадии «уже оплатил/клиент» — только для ручной отправки в CRM (mini_api._default_template). Планировщик с
# 2026-12-11 решает по билету на ЭТОТ ивент (db.event_recipients: pagado / pago_avisado): стадию «Купил билет»
# никто не сбрасывает, и покупатель прошлого ивента получал тексты оплатившего про ивент, на который не покупал.
PAID_STAGES = {"event_attended", "client_agency"}


def _pagado(ld: dict) -> bool:
    """Билет на этот ивент (или клиент агентства) — или написал «ya pagué» и ждет подтверждения: билет не продаем,
    шлем текст оплатившего (время и адрес), без ссылки и фото."""
    return bool(ld.get("pagado") or ld.get("pago_avisado"))

# Напоминание о видеозвонке (сценарий 49).
VIDEOCALL_SCENARIO = 49
VIDEOCALL_REMIND_BEFORE_MIN = 120  # напоминаем за 2 часа до звонка
VIDEOCALL_TOLERANCE_MIN = 30       # окно допуска ±30 мин (тик почасовой — см. run_videocall_reminders)
VIDEOCALL_BATCH = 30
# Часовой пояс Мехико: время звонка лиду и «сегодня/завтра» для напоминаний об ивенте.
CDMX_TZ = ZoneInfo("America/Mexico_City")
# Окно отправки напоминаний об ивенте по Мехико: [10:00, 20:00). Тик почасовой — без окна
# «завтра ивент» ушло бы в первый тик после полуночи (решение владелицы 2026-10-21).
EVENT_SEND_HOUR_FROM = 10
EVENT_SEND_HOUR_TO = 20


def _bubbles(template: str) -> list[str]:
    return [p.strip() for p in (template or "").split("\n\n") if p.strip()]


def _personalize(text: str, name: str | None) -> str:
    """Подстановка имени в follow-up: [имя] → имя, если известно; если нет — убираем
    чисто ('Hola [имя]!' → 'Hola!'). НИКОГДА 'guapo' ни другого обращения-заменителя —
    та же линия, что и в основном промпте (anna_prompt_v5.md: NUNCA 'guapo')."""
    display = (name or "").strip()
    if display:
        return text.replace("[имя]", display)
    return text.replace("Hola [имя]!", "Hola!")


def _fill_event(template: str, settings_map: dict) -> str:
    """Подставить время/адрес из app_settings в плейсхолдеры сценария."""
    addr = settings_map.get("event_address") or ""
    hora = (settings_map.get("event_time") or "").strip()
    if not hora:
        # ивент без объявленного времени (Канкун 2026-12-09): «Te espero a las [hora]» → «Te espero»
        template = re.sub(r"\s*a las \[hora\]", "", template, flags=re.IGNORECASE)
        # тексты из базы ставят [event_time] (№47/№50/№54): пустое время иначе выкидывало сообщение целиком
        # (sender не шлёт пузырь с пустой меткой) — «y empieza a las [event_time],» → «,», «a las [event_time]» → «»
        template = re.sub(r"\s+y\s+empieza\s+a\s+las\s+\[event_time\]", "", template, flags=re.IGNORECASE)
        template = re.sub(r"\s*a\s+las\s+\[event_time\]", "", template, flags=re.IGNORECASE)
    return (template
            .replace("[hora]", hora)
            .replace("[dirección, lugar, parking]", addr)
            .replace("[dirección]", addr))


# ===== A) Follow-up =====

def _followup_window_open(now: datetime | None = None) -> bool:
    """Догоны — только днём по Мехико (окно напоминаний об ивенте)."""
    local = (now or datetime.now(timezone.utc)).astimezone(CDMX_TZ)
    return EVENT_SEND_HOUR_FROM <= local.hour < EVENT_SEND_HOUR_TO


def _canal_activo(phone: str) -> bool:
    """Бот сейчас только в Telegram (2026-11-28): без ключа Wazzup писать в WhatsApp нечем. Иначе авто-рассылка
    каждый час пробовала бы отправить такому лиду и падала."""
    return phone.startswith("tg_") or bool(settings.wazzup_token)


async def _dia_de_recordatorio(now: datetime) -> bool:
    """Сегодня (по Мехико) уходит напоминание об ивенте (T-1 / день ивента) — interes.dia_de_recordatorio.
    Настройки не прочитались — считаем, что да: догон аудитории ивента подождет тик, двойного сообщения не будет."""
    try:
        s = await db.get_settings(EVENT_KEYS)
    except Exception:
        logger.exception("followups: настройки ивента не прочитались — аудиторию ивента сегодня не догоняю")
        return True
    return interes.dia_de_recordatorio(s, now.astimezone(CDMX_TZ).date())


async def run_followups(now: datetime | None = None) -> int:
    """Разослать очередные ХОЛОДНЫЕ фоллоу-апы (#33/#36/#38). Вернуть число отправленных.

    Антибан WhatsApp: суточный лимит cold_followup_daily_cap (счётчик в app_settings) + пауза между лидами.
    В Telegram ни лимита, ни пауз (владелица 2026-11-28: «в тг похер скок»). Тихое окно — в db.due_followups.
    Один проактивный текст за раз (2026-12-11): не догоняем, если за 20 часов лиду что-то уходило, а за день до
    ивента и в день ивента — аудиторию ивента (ей уходит напоминание); оба фильтра в db.due_followups."""
    now = now or datetime.now(timezone.utc)
    # не пишем ночью: с 10 до 20 по Мехико, как напоминания об ивенте (2026-11-28)
    if not _followup_window_open(now):
        logger.info("followups: вне окна %d–%d по Мехико — позже", EVENT_SEND_HOUR_FROM, EVENT_SEND_HOUR_TO)
        return 0
    cap = settings.cold_followup_daily_cap
    sent_today = await db.get_daily_counter(COLD_COUNTER)
    wa_left = cap - sent_today          # остаток дневного лимита WhatsApp
    leads = await db.due_followups(list(funnel.NO_FOLLOWUP_STAGES), funnel.MAX_FOLLOWUPS,
                                   settings.followup_quiet_hours,
                                   limit=FOLLOWUP_BATCH,
                                   max_silence_days=settings.followup_max_silence_days,
                                   sin_audiencia_evento=await _dia_de_recordatorio(now))
    done = 0
    for ld in leads:
        phone = ld["phone"]
        wa = not phone.startswith("tg_")
        if wa and wa_left <= 0:
            continue  # WhatsApp: дневной лимит исчерпан, остальным завтра; Telegram — без лимита
        try:
            if not _canal_activo(phone):
                await db.clear_followup(phone)   # WhatsApp без ключа — не догоняем
                continue
            count = ld["followup_sent_count"]
            if count >= funnel.MAX_FOLLOWUPS:
                continue  # подстраховка (query и так фильтрует < MAX)
            # Стадийный выбор: какой догон слать зависит от состояния лида (анкета/звонок/
            # холодный), а не от позиции в лестнице. None → не догоняем (звонок назначен).
            # Telegram (режим agent): выбор по данным, фото и звонку; не агентство — её догон агентства ниже
            tg = phone.startswith("tg_") and ld.get("interest") != "agency"
            scenario_id = funnel.followup_tg(ld) if tg else funnel.followup_scenario_for(ld)
            if scenario_id is None:
                # не догоняем — снимаем таймер (иначе лид вечно в выборке и забивает батч из 30);
                # новое сообщение лида взведет таймер заново
                await db.clear_followup(phone)
                continue
            next_days = funnel.FOLLOWUP_INTERVALS[count]
            if ld.get("interest") == "agency":
                # Ветка агентства — её догон дословно, один раз (решение 2026-10-24); дальше
                # лестницу не продолжаем: ответ лида ведёт ai_conversation.servicio_paso.
                if count >= 1:
                    await db.mark_followup_sent(phone, None)
                    continue
                # её догон агентства; текст можно поправить во вкладке «Фоллоу апы» (textos_auto, 2026-12-02)
                sent = await sender.send(phone, _bubbles(await textos_auto.get("fu_agencia") or "\n\n".join(servicio.DOGON)))
                if sent == 0:
                    logger.warning("followup: send=0 для %s — не помечаю, повтор позже", phone)
                    continue
                await db.mark_followup_sent(phone, None)
                done += 1
                if wa:
                    wa_left -= 1
                    await db.incr_daily_counter(COLD_COUNTER)
                    await _lead_pause(COLD_LEAD_PAUSE)
                continue
            # готовый текст (Telegram) или сценарий из базы
            tmpl = await textos_auto.for_followup(scenario_id)       # исправленный во вкладке или прежний
            if not tmpl:
                logger.error("followup: нет template сценария %s", scenario_id)
                await escalation.notify_error("scheduler.followup", f"нет сценария {scenario_id}")
                continue
            name = ld.get("whatsapp_name") or ld.get("name")
            bubbles = [_personalize(b, name) for b in _bubbles(tmpl)]
            sent = await sender.send(phone, bubbles)
            if sent == 0:
                # Wazzup не принял (send не бросает, вернул 0) — НЕ жжём ступень лестницы,
                # не считаем в лимит, повторим на следующем тике.
                logger.warning("followup: send=0 для %s — не помечаю, повтор позже", phone)
                continue
            next_at = (None if next_days is None
                       else datetime.now(timezone.utc) + timedelta(days=next_days))
            await db.mark_followup_sent(phone, next_at)
            done += 1
            if wa:
                wa_left -= 1
                await db.incr_daily_counter(COLD_COUNTER)  # суточный лимит WhatsApp
                await _lead_pause(COLD_LEAD_PAUSE)  # антибан-пауза между лидами WhatsApp
        except Exception as e:
            logger.exception("followup упал для %s", phone)
            await escalation.notify_error("scheduler.followup", repr(e), phone)
    if done:
        logger.info("followups: отправлено %d", done)
    return done


# ===== B) Напоминания об ивенте =====

async def run_event_reminders(now: datetime | None = None) -> int:
    """Разослать напоминания об ивенте, если сегодня T-1 или день ивента. Вернуть число.

    «Сегодня» и окно отправки считаем по Мехико, не по UTC: в 18:00 17.11 по Мехико
    в UTC уже 18.11, и раньше «сегодня ивент» ушло бы на день раньше."""
    local = (now or datetime.now(timezone.utc)).astimezone(CDMX_TZ)
    if not (EVENT_SEND_HOUR_FROM <= local.hour < EVENT_SEND_HOUR_TO):
        logger.info("event reminders: %s по Мехико вне окна %02d:00-%02d:00 — пропуск",
                    local.strftime("%H:%M"), EVENT_SEND_HOUR_FROM, EVENT_SEND_HOUR_TO)
        return 0
    today = local.date()
    s = await db.get_settings(EVENT_KEYS)
    if s.get("event_active") != "1":
        return 0
    date_str = s.get("event_date")
    if not date_str:
        return 0
    try:
        event_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        logger.warning("event_date некорректен: %r — пропуск", date_str)
        return 0

    # Прошедший ивент (T+2 и дальше) — ни напоминаний, ни FOMO-медиа (ниже ни одна ветка
    # не срабатывает; явная проверка — чтобы правка веток случайно это не сломала).
    if today > event_date + timedelta(days=1):
        return 0
    if today < event_date - timedelta(days=1):
        return 0
    # когда объявлен ивент: билет «на этот ивент» и лист ожидания именно этого ивента (db.event_recipients)
    desde = await memory.evento_desde()
    if today == event_date - timedelta(days=1):
        # T-1 (владелица 2026-11-29): оплатившим №50, только время и адрес, без фото; остальным продающий текст
        # со ссылкой на билет и фото прошлых ивентов
        return await _send_event_batch("remind_1d", REMIND_1D_SCENARIO, s, date_str,
                                       attach_photos=True, photos_unpaid_only=True,
                                       unpaid_text=await textos_auto.get("ev_dia_antes") or REMIND_1D_UNPAID,
                                       desde=desde)
    if today == event_date:
        # Ивент уже начался (время начала из CRM, по Мехико) — «hoy… todavía estás a tiempo… [ссылка]» и фото не
        # шлем: порции по 30 за почасовой тик дотягивали рассылку до начала и позже (2026-12-11). Время не
        # разобрали — как раньше, до конца окна 10–20.
        if interes.evento_empezado(s, local):
            logger.info("day-of: ивент %s уже начался (%s по Мехико) — напоминания не шлю", date_str,
                        local.strftime("%H:%M"))
            return 0
        inicio = interes.inicio_evento(s)
        return await _send_event_daytime(s, date_str, desde=desde,
                                         hasta_inicio=(inicio - local).total_seconds() if inicio else None)
    if today == event_date + timedelta(days=1):
        # Утренний check-in на следующий день после ивента (сценарий 23) — без медиа (ивент прошёл).
        # Только оплатившим/пришедшим: «cómo te fue ayer?» тому, кто не был, звучит нелепо.
        # Опрос после ивента включен — вместо check-in уходит он (encuesta, в 12:00, только пришедшим из списка):
        # два почти одинаковых сообщения в один день гостю не шлем (2026-11-28)
        if (await db.get_settings(["post_event_survey_enabled"])).get("post_event_survey_enabled") == "1":
            return 0
        return await _send_event_batch("checkin_morning", CHECKIN_MORNING_SCENARIO, s, date_str,
                                       only_paid=True, desde=desde)
    return 0


async def _send_event_batch(kind: str, scenario_id: int, settings_map: dict,
                            date_str: str, attach_photos: bool = False,
                            only_paid: bool = False,
                            photos_unpaid_only: bool = False, unpaid_text: str | None = None,
                            desde: datetime | None = None) -> int:
    tmpl = await textos_auto.for_scenario(scenario_id)
    if not tmpl:
        logger.error("event reminder: нет template сценария %s", scenario_id)
        await escalation.notify_error("scheduler.event", f"нет сценария {scenario_id}")
        return 0
    text = _fill_event(tmpl, settings_map)
    bubbles = _bubbles(text)
    bubbles_unpaid = _bubbles(_fill_event(unpaid_text, settings_map)) if unpaid_text else None
    # LIMIT + батч (антибан: не всё разом). Остаток уйдёт на следующих тиках — дедуп
    # уже в самом SQL-запросе (event_recipients), LIMIT реально означает «следующие».
    # exclude_phones: тестовые/bypass-номера не должны попадать в реальную рассылку.
    recipients = await db.event_recipients(list(funnel.EVENT_REMINDER_EXCLUDE_STAGES),
                                           kind, date_str, limit=EVENT_REMINDER_BATCH,
                                           exclude_phones=await db.bypass_phone_set(),
                                           only_paid=only_paid, desde=desde)
    sent = 0
    for ld in recipients:
        phone = ld["phone"]
        try:
            if not _canal_activo(phone):
                continue  # WhatsApp без ключа — писать нечем
            if await db.event_reminder_sent(phone, kind, date_str):
                continue  # уже слали это напоминание на эту дату — идемпотентность
            # не купил и для него свой текст: со ссылкой на билет, ссылку шлем даже если уже видел (как в день ивента)
            unpaid = bubbles_unpaid is not None and not _pagado(ld)
            ok = await (sender.send(phone, bubbles_unpaid, allow_repeat_links=True) if unpaid
                        else sender.send(phone, bubbles))
            if ok == 0:
                continue  # Wazzup не принял — не логируем маркер, повторим на след. тике
            await db.log_event_reminder(phone, kind, date_str)
            sent += 1
            if attach_photos and not (photos_unpaid_only and _pagado(ld)):
                # FOMO: фото атмосферы после текста. Дедуп по дате ивента (вар. B) — не
                # повторяем этому лиду в рамках этого ивента. Сбой не роняет напоминание.
                try:
                    await actions.send_event_photos(phone, event_date=date_str)
                except Exception:
                    logger.exception("FOMO-фото к напоминанию %s упало для %s", kind, phone)
            await _lead_pause(WARM_LEAD_PAUSE)  # антибан-пауза между лидами (без суточного лимита)
        except Exception as e:
            logger.exception("event reminder %s упал для %s", kind, phone)
            await escalation.notify_error("scheduler.event", repr(e), phone)
    if sent:
        logger.info("event reminder %s: отправлено %d (дата %s)", kind, sent, date_str)
    return sent


async def _send_event_daytime(settings_map: dict, date_str: str, desde: datetime | None = None,
                              hasta_inicio: float | None = None) -> int:
    """День ивента: оплатившим/членам — Шаблон A (#47, без ссылки), остальным —
    Шаблон B (#54, призыв + ссылка на билет).

    «Оплатил» = _pagado: билет на этот ивент / клиент агентства / ждет подтверждения своего «ya pagué»
    (db.event_recipients, 2026-12-11). Клиенты агентства
    (whitelist) в выборку не попадают вовсе (event_recipients фильтрует w.phone IS NULL).
    Неоплатившим ссылку шлём ВСЕГДА (allow_repeat_links=True): факт оплаты важнее дедупа
    по тексту — «видел ссылку» ≠ «оплатил». Один day-of на лида (идемпотентность по kind).
    hasta_inicio — сколько секунд от начала тика до начала ивента: порция с паузами между лидами идет до ~20 минут,
    и ивент может начаться посреди нее — тогда остальным не шлем (2026-12-11). None — время начала неизвестно.
    """
    kind = "remind_day"
    tmpl_paid = await textos_auto.for_scenario(REMIND_DAY_SCENARIO)      # A: без ссылки
    tmpl_unpaid = await textos_auto.for_scenario(REMIND_DAY_UNPAID_SCENARIO)  # B: со ссылкой
    if not tmpl_paid or not tmpl_unpaid:
        logger.error("day-of: нет шаблона %s/%s", REMIND_DAY_SCENARIO, REMIND_DAY_UNPAID_SCENARIO)
        await escalation.notify_error("scheduler.event",
                                      f"нет сценария {REMIND_DAY_SCENARIO}/{REMIND_DAY_UNPAID_SCENARIO}")
        return 0
    recipients = await db.event_recipients(list(funnel.EVENT_REMINDER_EXCLUDE_STAGES),
                                           kind, date_str, limit=EVENT_REMINDER_BATCH,
                                           exclude_phones=await db.bypass_phone_set(), desde=desde)
    sent = 0
    reloj = asyncio.get_running_loop().time   # монотонные часы: сколько прошло с начала тика (now в тестах подставной)
    limite = None if hasta_inicio is None else reloj() + hasta_inicio
    for ld in recipients:
        phone = ld["phone"]
        if limite is not None and reloj() >= limite:
            logger.info("day-of: ивент начался посреди рассылки — остальным %s не шлю", date_str)
            break
        try:
            if not _canal_activo(phone):
                continue  # WhatsApp без ключа — писать нечем
            if await db.event_reminder_sent(phone, kind, date_str):
                continue  # один day-of на лида на эту дату (идемпотентность), любой шаблон
            paid = _pagado(ld)
            bubbles = _bubbles(_fill_event(tmpl_paid if paid else tmpl_unpaid, settings_map))
            ok = await sender.send(phone, bubbles, allow_repeat_links=not paid)
            if ok == 0:
                continue  # Wazzup не принял — маркер не логируем, повторим на след. тике
            await db.log_event_reminder(phone, kind, date_str)
            sent += 1
            if not paid:
                # FOMO неоплатившим: до 3 фото атмосферы (EVENT_PHOTO_COUNT), без видео —
                # второе медиа-место в лестнице, бережём антибан-объём. Дедуп по дате (вар. B).
                try:
                    await actions.send_event_photos(phone, event_date=date_str)
                except Exception:
                    logger.exception("FOMO-фото день-ивента упало для %s", phone)
            await _lead_pause(WARM_LEAD_PAUSE)  # антибан-пауза между лидами (без суточного лимита)
        except Exception as e:
            logger.exception("day-of reminder упал для %s", phone)
            await escalation.notify_error("scheduler.event", repr(e), phone)
    if sent:
        logger.info("day-of reminder: отправлено %d (дата %s)", sent, date_str)
    return sent


# ===== C) Напоминание о видеозвонке за ~2 часа =====

async def run_videocall_reminders(now=None) -> int:
    """Напомнить о видеозвонке за ~2 часа (сценарий 49). Вернуть число отправленных.

    Окно [now+1.5ч, now+2.5ч]: попадаем в «за 2 часа» с допуском ±30 мин на дискретность
    почасового тика. Окно шириной 60 мин при часовом тике → каждый звонок покрыт ровно
    одним тиком (плюс идемпотентность videocall_reminded_at страхует от дублей).
    """
    now = now or datetime.now(timezone.utc)
    start = now + timedelta(minutes=VIDEOCALL_REMIND_BEFORE_MIN - VIDEOCALL_TOLERANCE_MIN)
    end = now + timedelta(minutes=VIDEOCALL_REMIND_BEFORE_MIN + VIDEOCALL_TOLERANCE_MIN)
    leads = await db.due_videocall_reminders(start, end, limit=VIDEOCALL_BATCH)
    if not leads:
        return 0
    tmpl = await db.get_scenario_template(VIDEOCALL_SCENARIO)
    if not tmpl:
        logger.error("videocall reminder: нет template сценария %s", VIDEOCALL_SCENARIO)
        await escalation.notify_error("scheduler.videocall", f"нет сценария {VIDEOCALL_SCENARIO}")
        return 0
    sent = 0
    for ld in leads:
        phone = ld["phone"]
        try:
            # Время звонка показываем в часовом поясе CDMX (в БД — UTC).
            hora = ld["videocall_at"].astimezone(CDMX_TZ).strftime("%H:%M")
            bubbles = _bubbles(tmpl.replace("[hora]", hora))
            ok = await sender.send(phone, bubbles)
            if ok == 0:
                continue  # Wazzup не принял — не помечаем, повторим на след. тике
            await db.mark_videocall_reminded(phone)
            sent += 1
            await _lead_pause(WARM_LEAD_PAUSE)  # антибан-пауза между лидами (без суточного лимита)
        except Exception as e:
            logger.exception("videocall reminder упал для %s", phone)
            await escalation.notify_error("scheduler.videocall", repr(e), phone)
    if sent:
        logger.info("videocall reminders: отправлено %d", sent)
    return sent


# ===== C2) Напоминание в день звонка, как Аня (решение владелицы 2026-10-27) =====
# «buenos dias! tenemos una llamada hoy a las 9am» — в 08:00 по Мехико в день звонка; звонок раньше 09:00 — за час.
# Свой ключ call_reminder_enabled (по умолчанию 1), от scheduler_enabled не зависит. Глобальная пауза — только
# тестовым номерам. Одно напоминание на звонок (videocall_reminded_at; перенос его сбрасывает).
CALL_REMINDER_KEY = "call_reminder_enabled"
CALL_REMINDER_TEXT = "buenos dias! tenemos una llamada hoy a las {hora}"
CALL_REMINDER_TICK_SEC = 300               # каждые 5 минут
CALL_REMINDER_HOUR = 8                     # 08:00 по Мехико
CALL_REMINDER_LATE = timedelta(hours=2)    # тик пропустили дольше — «buenos dias» уже не к месту, не шлём


def hora_ana(dt: datetime) -> str:
    """Время в её формате: 9am, 11:30am, 1pm."""
    d = dt.astimezone(CDMX_TZ)
    h12 = d.hour % 12 or 12
    return (f"{h12}:{d.minute:02d}" if d.minute else f"{h12}") + ("am" if d.hour < 12 else "pm")


def momento_recordatorio(call_at: datetime) -> datetime:
    """Когда напоминать: 08:00 в день звонка; звонок раньше 09:00 — за час до него."""
    local = call_at.astimezone(CDMX_TZ)
    if local.hour < CALL_REMINDER_HOUR + 1:
        return local - timedelta(hours=1)
    return local.replace(hour=CALL_REMINDER_HOUR, minute=0, second=0, microsecond=0)


async def run_call_reminders(now: datetime | None = None) -> int:
    """Напоминание в день звонка. Вернуть число отправленных."""
    now = now or datetime.now(timezone.utc)
    try:
        s = await db.get_settings([CALL_REMINDER_KEY, "bot_paused"])
    except Exception:
        logger.exception("call reminders: настройки не прочитались — пропуск")
        return 0
    if (s.get(CALL_REMINDER_KEY) or "1") != "1":
        return 0
    paused = s.get("bot_paused") == "1"
    leads = await db.due_call_reminders(now, now + timedelta(hours=16))
    if not leads:
        return 0
    bypass = await db.bypass_phone_set() if paused else frozenset()
    sent = 0
    for ld in leads:
        phone, call_at = ld["phone"], ld["videocall_at"]
        if call_at.tzinfo is None:
            call_at = call_at.replace(tzinfo=timezone.utc)
        cuando = momento_recordatorio(call_at)
        if not (cuando <= now < min(call_at, cuando + CALL_REMINDER_LATE)):
            continue
        if paused and canonical_phone(phone) not in bypass:
            continue          # глобальная пауза: только тестовые номера
        try:
            if not await gcal.event_active(ld["videocall_event_id"], ld.get("videocall_calendar")):
                logger.info("call reminder [%s]: событие удалено или отменено — не напоминаю", phone)
                continue
        except Exception:
            logger.exception("call reminder [%s]: календарь не прочитался — не напоминаю", phone)
            continue
        try:
            # Telegram — с кнопками «Confirmo / Cambiar horario / Cancelar» (шаг 3, 2026-11-26)
            await confirmacion.antes_de_enviar(phone, call_at, now)
            texto = (await textos_auto.get("llamada_manana") or CALL_REMINDER_TEXT.format(hora="[hora]"))
            # абзацы — отдельные сообщения, как в предпросмотре вкладки; кнопки — к последнему
            ok = await sender.send(phone, _bubbles(texto.replace("[hora]", hora_ana(call_at))),
                                   keyboard=confirmacion.teclado_para(phone))
            if ok == 0:
                await confirmacion.no_enviado(phone)
                continue      # Wazzup не принял — повторим на следующем тике
            await confirmacion.enviado(phone, call_at)       # история для отчета: ушло
            await db.mark_videocall_reminded(phone)
            sent += 1
        except Exception as e:
            logger.exception("call reminder упал для %s", phone)
            await escalation.notify_error("scheduler.call_reminder", repr(e), phone)
    if sent:
        logger.info("call reminders: отправлено %d", sent)
    return sent


async def run_call_reminder_loop() -> None:
    """Цикл напоминаний в день звонка (каждые 5 минут), отдельно от почасового тика."""
    while True:
        try:
            await run_call_reminders()
        except Exception as e:
            logger.exception("run_call_reminders упал")
            await escalation.notify_error("scheduler.call_reminder", repr(e))
        try:
            import calsync
            await calsync.run()                             # звонок двигали в Google Календаре — CRM узнает
        except Exception as e:
            logger.exception("calsync упал")
            await escalation.notify_error("scheduler.calsync", repr(e))
        try:
            await confirmacion.alertar_sin_respuesta()      # «не подтвердил» за час до звонка
        except Exception as e:
            logger.exception("alertar_sin_respuesta упал")
            await escalation.notify_error("scheduler.call_confirm", repr(e))
        try:
            import post_call
            await post_call.run()            # «Как прошел созвон?» тому, кто вел звонок (2026-12-02)
        except Exception as e:
            logger.exception("post_call.run упал")
            await escalation.notify_error("scheduler.post_call", repr(e))
        try:
            await db.sync_test_flags()       # пересозданный тестовый лид скрыт в CRM за 5 минут, а не за час
        except Exception as e:
            logger.exception("sync_test_flags упал")
            await escalation.notify_error("scheduler.test_flags", repr(e))
        await asyncio.sleep(CALL_REMINDER_TICK_SEC)


# ===== Тик и цикл =====

async def _bot_paused() -> bool:
    """Глобальная пауза (тумблер в CRM). Сбой чтения → False (не паузим, безопасный дефолт)."""
    try:
        return (await db.get_settings(["bot_paused"])).get("bot_paused") == "1"
    except Exception:
        return False


async def _scheduler_enabled() -> bool:
    """Тумблер «Авто-рассылки» в CRM (app_settings.scheduler_enabled). По умолчанию ВЫКЛ:
    нет ключа или сбой чтения → False (безопасно: лучше не отправить, чем разослать залп).
    Ответы на входящие от него не зависят — только проактивные отправки планировщика."""
    try:
        return (await db.get_settings([SCHEDULER_ENABLED_KEY])).get(SCHEDULER_ENABLED_KEY) == "1"
    except Exception:
        logger.exception("scheduler: не прочитала scheduler_enabled — считаю выключенным")
        return False


# ===== D) Сводка «пауза» =====
# На паузе входящие сохраняются и помечаются обработанными: после снятия паузы бот на них
# НЕ ответит. Раз в час шлём, кто писал. Пока только Арине (escalation.notify_dev), Ане нет:
# решение 2026-10-23, сводки приходили слишком часто.
PAUSE_DIGEST_KEY = "pause_digest_last_at"   # app_settings: время последней сводки (ISO, UTC)
PAUSE_DIGEST_INTERVAL = timedelta(hours=1)
PAUSE_DIGEST_MAX_LINES = 20


def _fmt_phone(phone: str) -> str:
    return "+" + phone[3:] if phone.startswith("wa_") else phone


async def run_pause_digest(now: datetime | None = None) -> int:
    """Сводка админам о входящих за время паузы. Не чаще раза в час, при нуле молчим.
    Вернуть число лидов в сводке. Вызывается из tick только при bot_paused=1."""
    now = now or datetime.now(timezone.utc)
    last = None
    raw = await db.get_setting(PAUSE_DIGEST_KEY)
    if raw:
        try:
            last = datetime.fromisoformat(raw)
        except ValueError:
            logger.warning("pause digest: кривой %s=%r — считаю, что сводок не было",
                           PAUSE_DIGEST_KEY, raw)
    if last and now - last < PAUSE_DIGEST_INTERVAL:
        return 0
    # С прошлой сводки (без зазоров между тиками); первая — за последний час.
    # Начало паузы отсекает inbound_since: до неё бот ещё отвечал.
    since = last or now - PAUSE_DIGEST_INTERVAL
    bypass = await db.bypass_phone_set()
    rows = [r for r in await db.inbound_since(since)
            if canonical_phone(r["phone"]) not in bypass]
    if not rows:
        return 0
    total = sum(r["n"] for r in rows)
    lines = [f"⏸ Бот на паузе. С прошлой сводки написали {len(rows)} чел. "
             f"({total} сообщ.), бот им не ответит и после снятия паузы:"]
    for r in rows[:PAUSE_DIGEST_MAX_LINES]:
        name = f"{r['name']} " if r.get("name") else ""
        lines.append(f"• {name}{_fmt_phone(r['phone'])} ({r['n']})")
    if len(rows) > PAUSE_DIGEST_MAX_LINES:
        lines.append(f"… и ещё {len(rows) - PAUSE_DIGEST_MAX_LINES}")
    lines.append("Открой их вручную в WhatsApp или в CRM.")
    await escalation.notify_dev("\n".join(lines))
    await db.set_setting(PAUSE_DIGEST_KEY, now.isoformat())
    logger.info("pause digest: %d лидов, %d сообщений", len(rows), total)
    return len(rows)


async def run_memory_summaries(limit: int = 5) -> int:
    """Режим rag: обновить сводки памяти лидов, которые молчат > 6 ч (gpt-4.1-mini)."""
    if (await db.get_setting("reply_mode") or "").strip().lower() != "rag":
        return 0
    import ai_conversation
    return await ai_conversation.refresh_stale_summaries(limit=limit)


# ===== Соцсеть вместо фото: напоминание Ане (2026-11-27) =====
# Бот ждёт её «Подходит» / «Попросить фото» и лиду не пишет. Не нажала за RED_RECORDAR_HORAS — одно напоминание
# с теми же кнопками, только днём по Мехико (ночью не будим: напомним утром). Лиду ничего — поэтому и на паузе.
RED_RECORDAR_HORAS = 3
RED_RECORDAR_DESDE, RED_RECORDAR_HASTA = 9, 21


async def run_red_social_reminders(now: datetime | None = None) -> int:
    """Напомнить Ане про лидов, которые ждут одобрения соцсети. Вернуть число напоминаний."""
    now = now or datetime.now(timezone.utc)
    if not (RED_RECORDAR_DESDE <= now.astimezone(CDMX_TZ).hour < RED_RECORDAR_HASTA):
        return 0
    n = 0
    for lead in await db.red_pendientes_para_recordar(RED_RECORDAR_HORAS):
        red = actions.red_pendiente(lead)
        if not red:
            continue
        p = (lead.get("extra_data") or {}).get("red_pendiente") or {}
        try:
            at = datetime.fromisoformat(str(p.get("at")).replace("Z", "+00:00"))
            horas = max(RED_RECORDAR_HORAS, int((now - at).total_seconds() // 3600))
        except (TypeError, ValueError):
            horas = RED_RECORDAR_HORAS
        await escalation.notify_red_social(lead, red, horas=horas)
        await db.mark_red_recordado(lead["phone"])
        n += 1
    if n:
        logger.info("напоминание про соцсеть вместо фото: %d лидов", n)
    return n


async def tick() -> None:
    """Один проход планировщика. Сбой любой части → лог + technical-алерт, не роняет цикл."""
    # Тестовые номера скрыты в CRM (2026-11-29): пометка у лидов совпадает со списком «Тест» — до сводок, чтобы
    # тестовые туда не попали. Лидам ничего не уходит, поэтому и на паузе.
    try:
        await db.sync_test_flags()
    except Exception as e:
        logger.exception("sync_test_flags упал")
        await escalation.notify_error("scheduler.test_flags", repr(e))
    # Техсводка админам (расход OpenAI, сроки фактов, описание ивента) — и на паузе: лидам ничего не уходит
    try:
        import tech_report
        await tech_report.run()
    except Exception as e:
        logger.exception("tech_report.run упал")
        await escalation.notify_error("scheduler.tech_report", repr(e))
    # Утренние сводки команде (2026-11-28): лидам ничего не уходит, поэтому и на паузе
    try:
        import digest
        await digest.run()
    except Exception as e:
        logger.exception("digest.run упал")
        await escalation.notify_error("scheduler.digest", repr(e))
    # Напоминание Ане про соцсеть вместо фото — лиду ничего, поэтому и на паузе
    try:
        await run_red_social_reminders()
    except Exception as e:
        logger.exception("run_red_social_reminders упал")
        await escalation.notify_error("scheduler.red_social", repr(e))
    # Глобальная пауза (тех. режим): не шлём НИЧЕГО проактивно (догоны/напоминания) всем лидам.
    # Только сводка админам о том, кто писал на паузе (лидам ничего не уходит).
    if await _bot_paused():
        logger.info("scheduler: бот на паузе (тех. режим) — тик пропущен")
        try:
            await run_pause_digest()
        except Exception as e:
            logger.exception("run_pause_digest упал")
            await escalation.notify_error("scheduler.pause_digest", repr(e))
        return
    # Список при включении (golive): если процесс упал между включением и отправкой — здесь.
    try:
        import golive
        await golive.enviar_lista()
    except Exception as e:
        logger.exception("golive.enviar_lista упал")
        await escalation.notify_error("scheduler.golive_lista", repr(e))
    # Сводки памяти лидов (режим rag): лиду ничего не уходит, поэтому не зависит от
    # scheduler_enabled. Только при reply_mode=rag (при rag_test сводка строится перед ответом).
    try:
        await run_memory_summaries()
    except Exception as e:
        logger.exception("run_memory_summaries упал")
        await escalation.notify_error("scheduler.memory_summaries", repr(e))
    # Опрос после ивента и сводка отзывов (2026-11-03): свой ключ post_event_survey_enabled (по умолчанию 0), от
    # scheduler_enabled не зависит; сводка отзывов — и при выключенном опросе.
    try:
        import encuesta
        await encuesta.run()
    except Exception as e:
        logger.exception("encuesta.run упал")
        await escalation.notify_error("scheduler.encuesta", repr(e))
    # Отдельный тумблер авто-рассылок: догоны #32/#33/#36/#38/#59, напоминания об ивенте
    # (+FOMO-медиа), напоминания о звонке #49. Пока 0 — ничего не отправляем.
    if not await _scheduler_enabled():
        logger.info("scheduler: авто-рассылки выключены (scheduler_enabled≠1) — тик пропущен")
        return
    try:
        await run_followups()
    except Exception as e:
        logger.exception("run_followups упал")
        await escalation.notify_error("scheduler.followups", repr(e))
    try:
        import seguimientos
        await seguimientos.run()          # свои фоллоу апы из CRM (вкладка «Фоллоу апы», 2026-12-02)
    except Exception as e:
        logger.exception("seguimientos.run упал")
        await escalation.notify_error("scheduler.seguimientos", repr(e))
    try:
        import tras_llamada
        await tras_llamada.run()          # ивент: был звонок, не оплатил — через 2 и 5 дней (2026-12-07)
    except Exception as e:
        logger.exception("tras_llamada.run упал")
        await escalation.notify_error("scheduler.tras_llamada", repr(e))
    try:
        await run_event_reminders()
    except Exception as e:
        logger.exception("run_event_reminders упал")
        await escalation.notify_error("scheduler.events", repr(e))
    try:
        # напоминание #49 за 2 часа — только если нет её напоминания в день звонка (не дублировать)
        if (await db.get_settings([CALL_REMINDER_KEY])).get(CALL_REMINDER_KEY, "1") != "1":
            await run_videocall_reminders()
    except Exception as e:
        logger.exception("run_videocall_reminders упал")
        await escalation.notify_error("scheduler.videocall", repr(e))


async def run_loop() -> None:
    """Вечный цикл: тик сразу на старте (добьёт пропущенное за простой), затем каждый час.
    Останавливается отменой таска (CancelledError) в lifespan.shutdown."""
    while True:
        await tick()
        await asyncio.sleep(TICK_INTERVAL_SEC)
