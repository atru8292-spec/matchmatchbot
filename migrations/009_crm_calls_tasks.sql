-- CRM (2026-11-26, решение владелицы): записи созвонов с разбором и итогом + задачи по лидам.
-- Только ДОБАВЛЯЕМ таблицы — leads/messages и прочую схему не трогаем.
-- Аудио НЕ храним (решение владелицы): только расшифровку и разбор.

-- Созвон лида: запись (расшифровка + разбор AI) и/или итог, который отметил менеджер.
-- status — обработка записи: none (записи нет, только итог) | processing | done | failed.
-- outcome — итог созвона: bought | not_bought | thinking | no_show | rescheduled (NULL — не отмечен).
CREATE TABLE IF NOT EXISTS lead_calls (
  id             bigserial PRIMARY KEY,
  lead_phone     text NOT NULL REFERENCES leads(phone) ON DELETE CASCADE,
  call_at        timestamptz NOT NULL,
  status         text NOT NULL DEFAULT 'none'
                 CHECK (status IN ('none', 'processing', 'done', 'failed')),
  duration_sec   int,
  transcript     text,
  summary        jsonb,
  error          text,
  outcome        text
                 CHECK (outcome IS NULL OR outcome IN
                        ('bought', 'not_bought', 'thinking', 'no_show', 'rescheduled')),
  outcome_reason text,
  amount         numeric,
  currency       text,
  created_by     text,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_lead_calls_phone_call_at
  ON lead_calls (lead_phone, call_at DESC);

-- Задачи по лиду («перезвонить в пятницу», «прислать договор»). done_at NULL — не сделана.
-- source — откуда задача (manual — руками в CRM, call — из разбора созвона и т.п.).
CREATE TABLE IF NOT EXISTS lead_tasks (
  id         bigserial PRIMARY KEY,
  lead_phone text NOT NULL REFERENCES leads(phone) ON DELETE CASCADE,
  title      text NOT NULL,
  due_at     timestamptz,
  assignee   text,
  done_at    timestamptz,
  source     text,
  created_by text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_lead_tasks_done_due
  ON lead_tasks (done_at, due_at);
CREATE INDEX IF NOT EXISTS idx_lead_tasks_phone
  ON lead_tasks (lead_phone);
