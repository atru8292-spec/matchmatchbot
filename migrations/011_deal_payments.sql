-- Оплаты сделок (владелица 2026-11-28: «частичные оплаты — как надо, так и делаем»). Раньше у сделки было одно поле
-- paid_amount и одна дата paid_at (первой оплаты), и вторая оплата попадала в отчет за месяц первой. Теперь каждая
-- оплата — отдельная строка со своей суммой и датой; отчет «Получено» считает деньги по дате каждой оплаты.
-- deals.paid_amount остается: это сумма оплат (код держит ее равной сумме строк), deals.paid_at — дата первой оплаты.
-- Новая таблица, существующие не меняются. Идемпотентно: можно применять повторно.

CREATE TABLE IF NOT EXISTS deal_payments (
    id          bigserial PRIMARY KEY,
    deal_id     uuid NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
    lead_phone  text NOT NULL REFERENCES leads(phone) ON DELETE CASCADE,
    amount      numeric NOT NULL CHECK (amount > 0),    -- валюта — у сделки (deals.currency), одна на сделку
    paid_at     timestamptz NOT NULL DEFAULT now(),   -- когда деньги пришли (для отчета по месяцам)
    source      text,                                 -- crm | payment (кнопка/Stripe) | call | migration
    created_by  text,
    note        text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_deal_payments_paid_at ON deal_payments (paid_at);
CREATE INDEX IF NOT EXISTS idx_deal_payments_deal ON deal_payments (deal_id);

-- Перенос: у сделок, где оплата уже записана одной суммой, — одна строка оплаты на дату paid_at.
-- Только для сделок без строк оплат (повторное применение ничего не задвоит).
INSERT INTO deal_payments (deal_id, lead_phone, amount, paid_at, source, created_by)
SELECT d.id, d.lead_phone, d.paid_amount, COALESCE(d.paid_at, d.updated_at, now()), 'migration', d.created_by
FROM deals d
WHERE d.paid_amount IS NOT NULL AND d.paid_amount > 0
  AND NOT EXISTS (SELECT 1 FROM deal_payments p WHERE p.deal_id = d.id);
