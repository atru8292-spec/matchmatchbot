"""Общие бизнес-действия блока 13, переиспользуемые main и manager_bot.

Вынесены сюда, чтобы не плодить циклы импортов (main ↔ manager_bot). Зависят только
от db и sender. Подтверждение оплаты — единая точка: и кнопка менеджера, и будущий
Stripe-вебхук вызывают confirm_payment (source различает источник, логика не дублируется).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import db
import escalation
import funnel
import gcal
import sender
import tg_keyboards
from phones import is_tg
from config import settings

logger = logging.getLogger("matchmatch.actions")
_CDMX = ZoneInfo("America/Mexico_City")

INVITATION_URL_KEY = "invitation_url"
INVITATION_READY_KEY = "invitation_ready"

# selected_service → стадия при подтверждении оплаты. Неоднозначное (None/пусто) →
# manager_bot спросит Аню кнопками (payment_event / payment_client).
# Тарифов услуги больше нет: любой «сервис» → общий client_agency (детали — на звонке у Ани).
# Легаси-значения selected_service (starter/standard/vip) тоже сводим к client_agency.
SERVICE_TO_STAGE = {
    "event": "event_attended",
    "agency": "client_agency",
    "starter": "client_agency",
    "standard": "client_agency",
    "vip": "client_agency",
}


async def maybe_send_invitation(phone: str) -> bool:
    """Отправить картинку-приглашение, ЕСЛИ Аня отметила её готовой и задала URL.

    Пока invitation_ready != '1' или нет URL — не шлём (картинка под каждый ивент своя,
    отправляем только после подтверждения готовности). Вернуть True если отправлено.
    """
    s = await db.get_settings([INVITATION_URL_KEY, INVITATION_READY_KEY, "event_active"])
    if s.get("event_active") != "1":
        logger.info("ивент выключен (event_active≠1) — приглашение не шлём %s", phone)
        return False
    if s.get(INVITATION_READY_KEY) != "1" or not s.get(INVITATION_URL_KEY):
        logger.info("приглашение не готово (ready=%s, url=%s) — не шлём %s",
                    s.get(INVITATION_READY_KEY), bool(s.get(INVITATION_URL_KEY)), phone)
        return False
    return await sender.send_image(phone, s[INVITATION_URL_KEY])


EVENT_PHOTO_COUNT = 3  # фото за раз (антибан)
EVENT_VIDEO_COUNT = 1  # видео за раз (тяжёлое — одного достаточно)


async def send_event_photos(phone: str, event_date: str | None = None,
                            caption: str | None = None) -> int:
    """Прислать лиду до 3 случайных ФОТО с ивентов (если фото ещё не слали). Вернуть число.

    caption — необязательная подпись к первому фото (см. ai.py _maybe_announce_event_photo)."""
    return await _send_event_media(phone, "image", EVENT_PHOTO_COUNT, event_date, caption)


async def send_event_video(phone: str, event_date: str | None = None,
                           caption: str | None = None) -> int:
    """Прислать лиду 1 случайное ВИДЕО с ивента (если видео ещё не слали). Вернуть число.

    caption — необязательная подпись к видео (см. ai.py _maybe_announce_event_video)."""
    return await _send_event_media(phone, "video", EVENT_VIDEO_COUNT, event_date, caption)


async def _send_event_media(phone: str, media_type: str, count: int,
                            event_date: str | None = None,
                            caption: str | None = None) -> int:
    """Отправить медиа заданного типа с дедупом в рамках ивента (не повторяем тип лиду).

    event_date задаёт ивент (вар. B): на новый ивент шлём заново. Если не передан —
    берём активный event_date из настроек (одинаковый ключ у chat-reply и планировщика).
    Уже слали этот тип на этот ивент → 0. Нет медиа типа → 0. Отдельными сообщениями с
    антибан-паузой (внутри send_media). Сбой не роняет основной ответ (ловит вызывающий).
    caption — подпись, ставится только на ПЕРВОЕ отправленное медиа (для видео count
    всегда 1, так что без разницы; для фото-галереи не повторяем на каждой штуке).
    """
    s = await db.get_settings(["event_date", "event_active"])
    # Ивент выключен (прошёл / не анонсирован) — медиа ивента не шлём никому.
    if s.get("event_active") != "1":
        logger.info("ивент выключен (event_active≠1) — медиа (%s) не шлём %s", media_type, phone)
        return 0
    if event_date is None:
        event_date = s.get("event_date") or None
    if await db.event_media_sent(phone, media_type, event_date):
        logger.info("медиа ивента (%s) уже слалось %s (ивент %s) — пропуск (дедуп)",
                    media_type, phone, event_date)
        return 0
    items = await db.random_event_media(media_type, count)
    if not items:
        logger.info("медиа ивента (%s) нет в пуле — нечего слать %s", media_type, phone)
        return 0
    sent = 0
    for i, m in enumerate(items):
        if await sender.send_media(phone, m["storage_url"], m.get("media_type", media_type),
                                   event_date, caption if i == 0 else None):
            sent += 1
    logger.info("медиа ивента (%s): отправлено %d/%d %s", media_type, sent, len(items), phone)
    return sent


def stage_for_service(selected_service: str | None) -> str | None:
    """Стадия по selected_service лида (или None, если неоднозначно — спросить Аню)."""
    return SERVICE_TO_STAGE.get((selected_service or "").strip().lower())


async def confirm_payment(phone: str, target_stage: str, source: str = "manual") -> None:
    """Подтвердить оплату: сменить стадию + (для ивента) отправить приглашение.

    ЕДИНАЯ точка: кнопка менеджера и будущий Stripe-вебхук зовут её же. source —
    'manual' | 'stripe' | ... (для лога/аудита).
    """
    # set_funnel_stage возвращает True только если стадия РЕАЛЬНО сменилась. Приглашение
    # шлём лишь на первом подтверждении — защита от двойного клика/повторного вебхука Stripe.
    changed = await db.set_funnel_stage(phone, target_stage, meta={"payment": source})
    if target_stage in ("event_attended", "client_agency"):
        # сделка — и при повторе: record_payment сам не задваивает (оплата после итога «купил» — та же сделка)
        await _deal_paid(phone, target_stage, source)
    if changed and target_stage == "event_attended":
        await maybe_send_invitation(phone)
        await _add_to_guest_list(phone)
        # список гостей в CRM (2026-11-27): оплатил → «оплатил» у текущего ивента
        import event_guests
        await event_guests.paid_automatically(phone, source)
    logger.info("оплата подтверждена [%s] → %s (source=%s, changed=%s)",
                phone, target_stage, source, changed)


async def _deal_paid(phone: str, target_stage: str, source: str) -> None:
    """Сделка по оплате (план Риты): билет — сделка «ивент» купил, оплачено = цена билета, дата ивента;
    агентство — сделка «подбор» купил, дата оплаты (сумму вписывают в CRM). Сбой не ломает оплату."""
    import deals
    try:
        if target_stage == "event_attended":
            s = await db.get_settings(["event_date", "event_price_nonmember", "event_price_member"])
            price = deals.parse_money(s.get("event_price_nonmember") or s.get("event_price_member"))
            ev = None
            try:
                ev = datetime.strptime((s.get("event_date") or "").strip(), "%Y-%m-%d").date()
            except ValueError:
                pass
            await deals.record_payment(phone, product="event", amount=price, currency="MXN", event_date=ev,
                                       by=f"оплата ({source})", source="payment")
        else:
            await deals.record_payment(phone, product="agency", by=f"оплата ({source})", source="payment")
    except Exception as e:
        # оплата уже подтверждена — сбой сделки её не ломает: лог + техалерт, сделку можно поправить в CRM
        logger.exception("сделка по оплате не записалась [%s]", phone)
        try:
            await escalation.notify_error("actions.deal_paid", repr(e), phone)
        except Exception:
            logger.exception("алерт о сделке не ушёл [%s]", phone)


async def save_anketa_if_complete(phone: str) -> bool:
    """Si la videollamada YA se agendó (no solo name+email) y aún no se guardó — añadir
    fila al Sheet «Solicitudes».

    ИСПРАВЛЕНО (2026-08-15, найдено code-review): antes usaba funnel.anketa_complete
    (solo name+email) — con la anketa recortada eso se cumple MUCHO antes de agendar,
    escribiendo la fila con city/country/desired_partner_age siempre vacíos para
    SIEMPRE (dedup anketa_saved no permite reescribir). anketa_ready_to_save exige
    además funnel_stage='videocall_set' — mejor checkpoint, más datos ya recolectados.

    Гибрид чат→Sheet: базовые колонки + Extra(JSON) под будущие поля. Дедуп: extra_data.
    anketa_saved (одна строка на лида). Не критично: сбой не роняет ответ (ловит вызывающий).
    Вернуть True если записали.
    """
    if not settings.google_sheet_id:
        return False
    lead = await db.get_lead_by_phone(phone)
    if not lead or not funnel.anketa_ready_to_save(lead):
        return False
    if await db.anketa_saved(phone):
        return False
    full_name = " ".join(x for x in [lead.get("name"), lead.get("last_name")] if x)
    # лид из Telegram: в ключе tg_<id> — id Telegram, не телефон; телефон — тот, что он дал (2026-11-26)
    source = tg_keyboards.contact_phone(lead) or "" if is_tg(phone or "") else (phone or "")
    digits = "".join(c for c in source if c.isdigit())
    dob = lead.get("date_of_birth")
    dob_s = dob.isoformat() if hasattr(dob, "isoformat") else (dob or "")
    marital = "Soltero" if lead.get("is_single") else (lead.get("marital_status") or "")
    # Extra(JSON) — поля из чат-квалификации + запас под будущие поля анкеты
    extra = json.dumps({"marital_status": marital, "profession": lead.get("profession") or ""},
                       ensure_ascii=False)
    registered = datetime.now(_CDMX).strftime("%Y-%m-%d %H:%M")
    try:
        await gcal.append_anketa_row(
            full_name, lead.get("email") or "", ("+" + digits) if digits else "",
            dob_s, lead.get("city") or "", lead.get("country") or "",
            lead.get("business_link") or "", str(lead.get("desired_partner_age") or ""),
            lead.get("interest") or "", extra, registered)
        await db.mark_anketa_saved(phone)
        logger.info("анкета записана в Sheet Solicitudes: %s", phone)
        return True
    except Exception:
        logger.exception("save_anketa_if_complete упал [%s]", phone)
        return False


def _guest_age(lead: dict) -> str:
    """Возраст гостя для листа: из date_of_birth (точнее), фолбэк на поле age. '' если нет."""
    dob = lead.get("date_of_birth")
    if hasattr(dob, "year"):
        today = datetime.now(_CDMX).date()
        return str(today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)))
    a = lead.get("age")
    return str(a) if a else ""


async def _add_to_guest_list(phone: str) -> None:
    """Вписать оплатившего ивент в гостевой список Ани — вкладку текущего ивента.

    Книга — google_guest_sheet_id (боевая книга Ани); имя вкладки — настройка
    event_guest_tab (агентство создаёт вкладку сама). Пишем муж-блок Men/Emails/Number/
    Age/Profession из анкеты; Pago/Photos/Notes и женский блок не трогаем.
    Не критично: сбой/не настроено НЕ ломает подтверждение оплаты — Аня получает алерт
    и вписывает вручную.
    """
    if not settings.google_guest_sheet_id:
        return  # книга гостевого списка не настроена — фича выключена
    # Всё тело в try/except: оплата УЖЕ подтверждена (стадия сменена ДО этого вызова),
    # поэтому любой сбой (Supabase/Sheets) не должен всплыть в confirm_payment — только
    # лог + алерт Ане, чтобы она вписала гостя вручную.
    lead = None
    try:
        lead = await db.get_lead_by_phone(phone)
        if not lead:
            logger.warning("гостевой список: лид %s не найден — пропуск", phone)
            return
        s = await db.get_settings(["event_guest_tab"])
        tab = (s.get("event_guest_tab") or "").strip()
        name = " ".join(x for x in [lead.get("name"), lead.get("last_name")] if x) \
            or lead.get("whatsapp_name") or ""
        digits = "".join(c for c in (phone or "") if c.isdigit())
        phone_disp = ("+" + digits) if digits else ""
        if not tab:
            # вкладка не задана — таблицу Ани пока не ведём (владелица 2026-11-27: «пока без таблицы Ани»):
            # гость уже в списке гостей CRM (event_guests), алерт «впиши вручную» не нужен
            logger.info("гостевой список: вкладка не задана, %s только в CRM", phone)
            return
        status = await gcal.append_guest_to_event_tab(
            tab, name, lead.get("email") or "", phone_disp,
            _guest_age(lead), lead.get("profession") or "")
        if status == "written":
            logger.info("гостевой список ивента: добавлен %s в «%s»", phone, tab)
        else:
            logger.warning("гостевой список: гость %s НЕ записан в «%s» (%s)", phone, tab, status)
            await escalation.notify_guest_list_issue(lead, tab, status)
    except Exception:
        logger.exception("гостевой список: сбой [%s] (оплата уже подтверждена)", phone)
        # алертим даже если упал сам lead-lookup — Аня получит хотя бы ссылку по номеру
        try:
            await escalation.notify_guest_list_issue(lead or {"phone": phone}, "", "error")
        except Exception:
            logger.exception("гостевой список: не смог отправить алерт [%s]", phone)


# ===== Соцсеть вместо фото: бот ждёт одобрения (решение владелицы 2026-11-27) =====
# «инст надо подтвердить сначала человеку, чтобы продолжать»; «не человек включается, а просто бот ждёт одобрения:
# если админ нажмёт ок, потом дальше ведёт переписку». Бот остаётся главным (mode не трогаем), на текст лида молчит,
# догоны не шлёт, пока в extra_data.red_pendiente его ник. Фото по-прежнему проверяется: одобренное фото снимает ожидание.
# Кнопки: Telegram (manager_bot) и CRM (crm_extra_api) — обе сюда.

# этапы до «Подходит»: только с них ставим «Подходит» (назад этап не откатываем)
_ANTES_DE_FOTO = (None, "new", "qualifying", "photo_pending")


def red_pendiente(lead: dict | None) -> str | None:
    """Ник/ссылка, которую ждут одобрить; None — не ждём (нет отметки или фото уже одобрено).
    Понимает и строку лида целиком (extra_data), и строку списка CRM (red_pendiente отдельной колонкой)."""
    lead = lead or {}
    if lead.get("photo_received"):
        return None
    p = lead.get("red_pendiente")
    if p is None:
        extra = lead.get("extra_data") if isinstance(lead.get("extra_data"), dict) else {}
        p = extra.get("red_pendiente")
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            return None
    return str(p.get("red")) if isinstance(p, dict) and p.get("red") else None


def foto_pendiente(lead: dict | None) -> bool:
    """Фото пограничное и ждет решения человека (2026-12-07: Рита вернула чат боту, не решив по фото, и бот стал снова
    просить фото). Фото уже одобрено — не ждем."""
    lead = lead or {}
    if lead.get("photo_received"):
        return False
    if lead.get("foto_pendiente") is not None:          # строка списка CRM
        return bool(lead.get("foto_pendiente"))
    extra = lead.get("extra_data") if isinstance(lead.get("extra_data"), dict) else {}
    return bool(extra.get("foto_pendiente"))


async def decidir_foto(phone: str, accion: str) -> str:
    """Решение по пограничному фото — кнопки в Telegram (manager_bot) и в карточке CRM, одна логика.
    accion: ok (подходит: бот продолжает) | otra (попросить другое) | no (не подходит: прощание, бот больше не пишет).
    Итог: ok | ya (уже решили: другая кнопка, повтор, дабл-клик) | stop (стоп или клиент) | error (решение записано,
    но бот не написал лиду — пусть человек напишет сам) | no_lead."""
    if accion not in ("ok", "otra", "no"):
        raise ValueError(accion)
    lead = await db.get_lead_by_phone(phone)
    if not lead:
        return "no_lead"
    if lead.get("do_not_contact") or await db.is_whitelisted(phone):
        return "stop"
    if foto_pendiente(lead) and not await db.clear_foto_pendiente(phone):
        return "ya"                                          # гонка: вторая кнопка в тот же миг
    # решаем по фото «на проверке»: нет таких — уже решили (повторное нажатие, старый алерт) — ничего не делаем
    if not await db.resolve_manual_photos(phone, {"ok": "ok", "otra": "retry", "no": "reject"}[accion]):
        return "ya"
    import main                                              # ленивый импорт: без циклов
    try:
        if accion == "ok":
            await db.mark_photo_received(phone, True)
            await db.set_funnel_stage(phone, "qualified", meta={"photo": "manual_ok"})
            await db.set_auto(phone)
            lead = await db.get_lead_by_phone(phone) or lead
            await main._run_ai(phone, lead, "[фото одобрено вручную]")
        elif accion == "otra":
            await db.set_auto(phone)
            await main._send_scenario(phone, 11)             # «otra foto donde estés tú solito», как вердикт retry
        else:
            title = await db.get_scenario_title(12)
            await db.block_lead(phone, f"Vision (ручной отказ): {title or 'фото неприемлемо'}")
            await main._send_scenario(phone, 12)
    except Exception as e:
        logger.exception("решение по фото записано, но бот не написал [%s]", phone)
        await escalation.notify_error("actions.decidir_foto", repr(e), phone)
        return "error"
    return "ok"


async def aprobar_red(phone: str) -> str:
    """«Подходит»: как одобренное фото — бот продолжает переписку (обычно приглашение на звонок).
    Итог: ok | manual (одобрено, но чат сейчас ведёт человек — бот не вклинивается) | ya (уже решили: другая кнопка,
    второй админ, дабл-клик или фото тем временем одобрено) | stop (стоп или клиент агентства) | error (одобрено, но бот
    не ответил — повтор не поможет, Аня пишет сама) | no_lead. Режим не трогаем: бот и так главный (ждал одобрения)."""
    import filters
    lead = await db.get_lead_by_phone(phone)
    if not lead:
        return "no_lead"
    if lead.get("do_not_contact") or await db.is_whitelisted(phone):
        return "stop"
    # один атомарный шаг на обе кнопки: снять ожидание (если лид ещё ждёт); сработает только одна
    if not red_pendiente(lead) or not await db.clear_red_pendiente(phone):
        return "ya"
    try:
        await db.claim_photo_received(phone)
        if lead.get("funnel_stage") in _ANTES_DE_FOTO:
            await db.set_funnel_stage(phone, "qualified", meta={"photo": "red_social_ok"})
        if filters._manual_active(lead):
            return "manual"
        lead = await db.get_lead_by_phone(phone) or lead
        import agente  # ленивый импорт: тяжёлый модуль агента и main нужны только здесь (без циклов импорта)
        import main
        await main._run_ai(phone, lead, agente.RED_APROBADA)
    except Exception as e:
        logger.exception("соцсеть одобрена, но бот не продолжил [%s]", phone)
        await escalation.notify_error("actions.aprobar_red", repr(e), phone)
        return "error"
    return "ok"


async def pedir_foto_tras_red(phone: str) -> str:
    """«Попросить фото»: ожидание снимаем, бот пишет её фразу и дальше ведёт сам (следующее фото — обычная проверка).
    Итог: ok | manual (чат ведёт человек — бот не пишет, фото просит человек) | ya | stop | error | no_lead."""
    import filters
    lead = await db.get_lead_by_phone(phone)
    if not lead:
        return "no_lead"
    if lead.get("do_not_contact") or await db.is_whitelisted(phone):
        return "stop"
    if not red_pendiente(lead) or not await db.clear_red_pendiente(phone):
        return "ya"
    if filters._manual_active(lead):
        return "manual"
    try:
        import agente
        if not await sender.send(phone, [agente.FOTOS_CORTA]):
            raise RuntimeError("sender.send: 0 сообщений ушло")
    except Exception as e:
        logger.exception("просьба о фото после соцсети не ушла [%s]", phone)
        await escalation.notify_error("actions.pedir_foto_tras_red", repr(e), phone)
        return "error"
    return "ok"
