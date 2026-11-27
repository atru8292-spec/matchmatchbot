-- Сделки (план Риты, 2026-11-27): у человека одна карточка и несколько сделок — например, билет на ивент
-- и подбор. Две воронки: event (ивент) и agency (подбор). Платежи — сколько реально пришло (paid_amount),
-- отдельно от суммы договора (amount).
-- Таблица deals уже была (пустая, из первой схемы, никем не используется) — ДОПОЛНЯЕМ, ничего не удаляем.
-- Идемпотентно: можно применять повторно.

ALTER TABLE deals ADD COLUMN IF NOT EXISTS paid_amount numeric;          -- сколько реально оплачено
ALTER TABLE deals ADD COLUMN IF NOT EXISTS lost_reason text;             -- код причины (deals.LOST_REASONS)
ALTER TABLE deals ADD COLUMN IF NOT EXISTS owner text;                   -- кто ведёт (Аня / Рита)
ALTER TABLE deals ADD COLUMN IF NOT EXISTS event_date date;              -- для ивента: на какой ивент билет
ALTER TABLE deals ADD COLUMN IF NOT EXISTS closed_at timestamptz;        -- когда купил / не купил
ALTER TABLE deals ADD COLUMN IF NOT EXISTS stage_changed_at timestamptz; -- последняя смена этапа
ALTER TABLE deals ADD COLUMN IF NOT EXISTS created_by text;

-- этапы: open (в работе) | proposal (предложение) | contract (договор) | won (купил) | lost (не купил) | deferred (позже)
ALTER TABLE deals ALTER COLUMN status SET DEFAULT 'open';
UPDATE deals SET status = 'open' WHERE status IS NULL OR status = 'pending';
ALTER TABLE deals ALTER COLUMN status SET NOT NULL;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'deals_product_check') THEN
    ALTER TABLE deals ADD CONSTRAINT deals_product_check CHECK (product IN ('event', 'agency'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'deals_status_check') THEN
    ALTER TABLE deals ADD CONSTRAINT deals_status_check
      CHECK (status IN ('open', 'proposal', 'contract', 'won', 'lost', 'deferred'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'deals_lead_phone_fkey') THEN
    ALTER TABLE deals ADD CONSTRAINT deals_lead_phone_fkey
      FOREIGN KEY (lead_phone) REFERENCES leads(phone) ON DELETE CASCADE;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_deals_closed_at ON deals (closed_at);
CREATE INDEX IF NOT EXISTS idx_deals_paid_at ON deals (paid_at);
