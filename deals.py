"""Сделки (план Риты «CRM & Telegram Sales Bot», 2026-11-27).

У человека одна карточка (leads) и несколько сделок (deals): билет на ивент и подбор — отдельно,
одна покупка не затирает другую. Две воронки:
  agency (подбор):  open → proposal → contract → won / lost / deferred
  event  (ивент):   open → won / lost / deferred
Деньги: amount — сумма договора/билета, paid_amount — сколько реально пришло (сумма строк deal_payments, каждая
оплата со своей датой; отчёт «Получено» — по датам оплат).
История этапов — в manager_actions (action='deal_stage', с датой), прошлое не перезаписывается.

Сделку закрывают три места, все через record_result (одна логика):
  итог созвона (crm_calls_api), перенос в «Купили»/«Не купили» (crm_leads_api), подтверждение оплаты (actions).
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

import db
import escalation

logger = logging.getLogger("matchmatch.deals")

PRODUCTS = ("agency", "event")
STAGES = ("open", "proposal", "contract", "won", "lost", "deferred")
# у билета нет договора; proposal у ивента — «был звонок, ждет оплаты», deferred — «следующий ивент» (2026-12-07)
EVENT_STAGES = ("open", "proposal", "won", "lost", "deferred")
CLOSED = ("won", "lost")
DEFAULT_CURRENCY = {"agency": "USD", "event": "MXN"}   # подбор — от $10,000 USD, ивент — 6,000 MXN

# Причины «не купил» — список из плана Риты (price, timing, competitor, not interested, no response,
# not qualified, other). Код в базе, подпись — на экране.
LOST_REASONS = ("price", "timing", "competitor", "not_interested", "no_response", "not_qualified", "other")
_REASON_WORDS = {
    "price": ("дорого", "цена", "денег", "expensive", "price", "caro"),
    "timing": ("не сейчас", "позже", "потом", "not now", "timing", "later", "después"),
    "competitor": ("другое агентство", "конкурент", "competitor", "otra agencia"),
    "not_interested": ("не интересно", "не интересует", "not interested", "no le interesa"),
    "no_response": ("пропал", "не отвечает", "молчит", "no response", "ghost"),
    "not_qualified": ("не подходит", "не подошёл", "not qualified", "no califica"),
}


def product_for(lead: dict | None) -> str:
    """Какая воронка по интересу лида: только ивент → event, иначе (агентство, оба, не знаем) → agency."""
    return "event" if (lead or {}).get("interest") == "event" else "agency"


def reason_code(text: str | None) -> str | None:
    """Свободный текст причины («дорого», «не сейчас, через полгода») → код из списка Риты; неизвестно → other."""
    t = (text or "").strip().lower()
    if not t:
        return None
    if t in LOST_REASONS:
        return t
    for code, words in _REASON_WORDS.items():
        if any(w in t for w in words):
            return code
    return "other"


def parse_money(raw) -> Decimal | None:
    """«6,000» / «6 000» / 6000 → Decimal; мусор/пусто → None."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float, Decimal)):
        d = Decimal(str(raw))
    else:
        s = re.sub(r"[^\d.]", "", str(raw).replace(",", ""))
        if not s:
            return None
        try:
            d = Decimal(s)
        except InvalidOperation:
            return None
    return d if d.is_finite() and d >= 0 else None


def stage_fields(new_status: str, now: datetime | None = None) -> dict:
    """Поля при смене этапа: закрытие ставит closed_at, возврат в работу — снимает."""
    now = now or datetime.now(timezone.utc)
    f: dict = {"status": new_status, "stage_changed_at": now}
    f["closed_at"] = now if new_status in CLOSED else None
    return f


async def log_stage(deal: dict, old: str | None, new: str, by: str | None, source: str) -> None:
    """История этапов сделки — в журнал действий (таймлайн карточки + аудит)."""
    try:
        await db.log_manager_action(deal["lead_phone"], "deal_stage", by or source,
                                    meta={"deal_id": str(deal["id"]), "product": deal.get("product"),
                                          "from": old, "to": new, "source": source})
    except Exception:
        logger.exception("deal_stage log failed: %s", deal.get("id"))


# Окно «исправления»: итог той же воронки, закрытый за эти дни, — это та же сделка (повтор, правка
# «купил → не купил», оплата пришла раньше итога). Позже — новая продажа (повторная покупка).
CORRECTION_DAYS = 7

# Один человек — одна запись за раз: два одновременных итога/оплаты не заводят две сделки
# (процесс бота один — хватает asyncio.Lock; при нескольких процессах — advisory lock в БД).
_locks: dict[str, asyncio.Lock] = {}


def _lock(phone: str) -> asyncio.Lock:
    lk = _locks.get(phone)
    if lk is None:
        if len(_locks) > 5000:
            for k in [k for k, v in _locks.items() if not v.locked()][:2500]:
                _locks.pop(k, None)
        lk = _locks[phone] = asyncio.Lock()
    return lk


async def _target_deal(phone: str, product: str, result: str, event_date: date | None) -> dict | None:
    """Какую сделку обновлять: открытую этой воронки; иначе (для купил/не купил) — закрытую недавно
    (CORRECTION_DAYS). Для ивента — только сделку того же ивента (event_date), если он известен."""
    rows = [d for d in await db.list_lead_deals(phone) if d["product"] == product]
    if product == "event" and event_date is not None:
        rows = [d for d in rows if d.get("event_date") in (None, event_date)]
    open_ = [d for d in rows if d["status"] in DEAL_OPEN_SET]
    if open_:
        return open_[0]
    if result in CLOSED:
        now = datetime.now(timezone.utc)
        recent = [d for d in rows if d["status"] in CLOSED and d.get("closed_at")
                  and (now - d["closed_at"]).total_seconds() < CORRECTION_DAYS * 86400]
        recent.sort(key=lambda d: d["closed_at"], reverse=True)
        if recent:
            return recent[0]
    return None


async def record_result(phone: str, *, result: str, lead: dict | None = None, product: str | None = None,
                        amount=None, currency: str | None = None, reason: str | None = None,
                        paid_amount=None, paid_at: datetime | None = None, event_date: date | None = None,
                        owner: str | None = None, by: str | None = None, source: str = "crm") -> dict:
    """Итог по сделке: result = won | lost | open (думает / не пришёл / перенёс — сделка в работе).

    Обновляем открытую сделку этой воронки (product не задан — по интересу лида) или недавно закрытую
    (повтор, исправление итога). Нет такой — заводим новую. Ничего не затираем: заметку дописываем,
    «кто ведёт» ставим, только если пусто, дату закрытия не двигаем, если итог не поменялся."""
    if result not in ("won", "lost", "open"):
        raise ValueError(f"bad result {result!r}")
    product = product or product_for(lead)
    if product not in PRODUCTS:
        raise ValueError(f"bad product {product!r}")
    async with _lock(phone):
        deal = await _target_deal(phone, product, result, event_date)
        now = datetime.now(timezone.utc)
        fields: dict = {}
        if result != "open" and (deal is None or deal["status"] != result):
            fields.update(stage_fields(result, now))
        if amount is not None and parse_money(amount) is not None:
            fields["amount"] = parse_money(amount)
        if currency:
            fields["currency"] = currency.upper()[:3]
        if result == "lost":
            fields["lost_reason"] = reason_code(reason) or "other"
            if reason and reason_code(reason) == "other":
                old_note = (deal or {}).get("notes") or ""
                if reason[:300] not in old_note:
                    fields["notes"] = (f"{old_note}\n{reason}" if old_note else reason)[:1000]
        pay_total = parse_money(paid_amount) if paid_amount is not None else None
        if pay_total is None and paid_at is not None:
            fields["paid_at"] = paid_at          # оплата пришла, сумму впишут в CRM
        if event_date is not None and not (deal or {}).get("event_date"):
            fields["event_date"] = event_date
        if owner and not (deal or {}).get("owner"):
            fields["owner"] = owner
        if deal is None:
            fields.setdefault("currency", DEFAULT_CURRENCY[product])
            if "status" not in fields:
                fields.update(stage_fields("open", now))
            deal = await db.create_deal(phone, product, created_by=by, **fields)
            await log_stage(deal, None, deal["status"], by, source)
            return await _paid_total(deal, pay_total, paid_at or now, by, source)
        old = deal["status"]
        updated = await db.update_deal(str(deal["id"]), **fields) if fields else deal
        if updated and updated["status"] != old:
            await log_stage(updated, old, updated["status"], by, source)
        return await _paid_total(updated or deal, pay_total, paid_at or now, by, source)


async def _paid_total(deal: dict, total, when, by, source) -> dict:
    """«Оплачено всего» из итога созвона: разница с уже внесенным — новая оплата (deal_payments). Меньше — не
    трогаем (уменьшают удалением оплаты в CRM)."""
    if total is None:
        return deal
    try:
        return await db.set_paid_total(str(deal["id"]), total, paid_at=when, source=source, created_by=by) or deal
    except db.PaidDecrease as e:
        logger.warning("deals: оплачено %s меньше внесенного %s — не меняю [%s]", total, e.current, deal.get("id"))
        return deal


DEAL_OPEN_SET = frozenset(db.DEAL_OPEN)


async def record_payment(phone: str, *, product: str, amount=None, currency: str | None = None,
                         event_date: date | None = None, by: str | None = None, source: str = "payment") -> dict | None:
    """Оплата подтверждена (кнопка менеджера / Stripe). Идемпотентно — повтор подтверждения не заводит
    вторую продажу:
      ивент — сделка на ЭТОТ ивент (event_date): есть — отметить оплату, если ещё не отмечена; нет — новая
              «купил» (билет на следующий ивент — отдельная сделка);
      подбор — купленная, но не оплаченная сделка → отметить оплату; иначе открытая → «купил» + оплата;
              иначе — новая «купил» с оплатой, только если оплаченной покупки ещё нет."""
    async with _lock(phone):
        return await _record_payment(phone, product=product, amount=amount, currency=currency,
                                     event_date=event_date, by=by, source=source)


async def _pay(deal: dict | None, amount, now, by, source) -> dict | None:
    """Отметить оплату на сделке. С суммой — строка в deal_payments (сумма и дата сделки пересчитаются сами), без
    суммы — только дата оплаты (сумму впишут в CRM)."""
    if deal is None:
        return None
    m = parse_money(amount) if amount is not None else None
    if m:
        return await db.add_deal_payment(str(deal["id"]), m, paid_at=now, source=source, created_by=by) or deal
    return await db.update_deal(str(deal["id"]), paid_at=now) or deal


async def _record_payment(phone: str, *, product: str, amount, currency, event_date, by, source) -> dict | None:
    now = datetime.now(timezone.utc)
    all_deals = [d for d in await db.list_lead_deals(phone) if d["product"] == product]
    if product == "event":
        if not event_date:
            # дата ивента не задана (настройки пустые): повтор кнопки или вебхука за сутки — тот же билет, не второй
            fresh = [d for d in all_deals if d["status"] == "won" and d.get("paid_at")
                     and (now - d["paid_at"]).total_seconds() < 86400]
            if fresh:
                return fresh[0]
        same = [d for d in all_deals if d.get("event_date") == event_date] if event_date else []
        if not same:
            # открытая без даты (бот: «был звонок, ждет оплаты», «следующий ивент», 2026-12-07) — она и оплачена
            same = [d for d in all_deals if d["status"] in DEAL_OPEN_SET and not d.get("event_date")]
        target = same[0] if same else None
        if target and target.get("paid_at"):
            return target                                   # уже оплачено — повтор
        if target:
            fields = stage_fields("won", now) if target["status"] != "won" else {}
            if event_date and not target.get("event_date"):
                fields["event_date"] = event_date
            if amount is not None and target.get("amount") is None:
                fields["amount"] = parse_money(amount)
            row = await db.update_deal(str(target["id"]), **fields) if fields else target
            if row and row["status"] != target["status"]:
                await log_stage(row, target["status"], row["status"], by, source)
            return await _pay(row, amount, now, by, source)
        row = await db.create_deal(phone, "event", created_by=by, currency=(currency or "MXN").upper(),
                                   amount=parse_money(amount), event_date=event_date, **stage_fields("won", now))
        await log_stage(row, None, "won", by, source)
        return await _pay(row, amount, now, by, source)
    unpaid_won = [d for d in all_deals if d["status"] == "won" and not d.get("paid_at")]
    if unpaid_won:
        return await _pay(unpaid_won[0], amount, now, by, source)
    open_ = [d for d in all_deals if d["status"] in DEAL_OPEN_SET]
    if open_:
        row = await db.update_deal(str(open_[0]["id"]), **stage_fields("won", now))
        if row:
            await log_stage(row, open_[0]["status"], "won", by, source)
        return await _pay(row, amount, now, by, source)
    if any(d["status"] == "won" and d.get("paid_at") for d in all_deals):
        return None                                         # уже есть оплаченная покупка — повтор
    row = await db.create_deal(phone, "agency", created_by=by, currency=(currency or "USD").upper(),
                               **stage_fields("won", now))
    await log_stage(row, None, "won", by, source)
    return await _pay(row, amount, now, by, source)


async def poner_etapa(phone: str, *, product: str, status: str, lead: dict | None = None, by: str | None = None,
                      source: str = "bot") -> dict | None:
    """Лид в «Лидах» на этом этапе: найти открытую сделку воронки (или завести) и переставить. Купил/не купил так не
    ставим (там сумма или причина). Сбой — лог и техалерт, не бросает (2026-12-07: лист ожидания, «ждет оплаты»)."""
    allowed = EVENT_STAGES if product == "event" else STAGES
    if status not in allowed or status in CLOSED:
        raise ValueError(f"bad status {status!r} for {product}")
    try:
        deal = await record_result(phone, result="open", lead=lead, product=product, by=by, source=source)
        if deal and deal.get("status") != status and deal.get("status") not in CLOSED:
            async with _lock(phone):
                updated = await db.update_deal(str(deal["id"]), **stage_fields(status))
            if updated:
                await log_stage(updated, deal.get("status"), status, by, source)
                return updated
        return deal
    except Exception as e:
        logger.exception("deal stage failed: %s → %s", phone, status)
        await escalation.notify_error("deals.poner_etapa", repr(e), phone)
        return None


async def record_result_safe(phone: str, **kw) -> dict | None:
    """То же, но сбой сделки не ломает основное действие (итог созвона, оплату) — лог + техалерт."""
    try:
        return await record_result(phone, **kw)
    except Exception as e:
        logger.exception("deal record failed: %s", phone)
        await escalation.notify_error("deals.record_result", repr(e), phone)
        return None
