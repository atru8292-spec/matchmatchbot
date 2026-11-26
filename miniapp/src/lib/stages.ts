// Стадии воронки: зеркало funnel.py (коды) + визуальные тона бейджей. Названия — в словаре
// i18n (ключи stage.<код>), RU-тексты совпадают с бэкендом. Источник истины по кодам/названиям —
// бэкенд; здесь дублируем для оффлайн-моков, порядка сортировки и английского интерфейса.
// Тона — из brand-guide (new серый, qualified синий, client_* зелёный, rejected/lost приглушённый).
import { getLang, tr } from "./i18n";
import type { FunnelStage } from "./types";

export type StageTone = "neutral" | "info" | "accent" | "primary" | "success" | "danger";

interface StageMeta {
  label: string;
  tone: StageTone;
}

export const STAGES: Record<FunnelStage, { tone: StageTone }> = {
  new: { tone: "neutral" },
  qualifying: { tone: "info" },
  photo_pending: { tone: "accent" },
  qualified: { tone: "info" },
  pitched: { tone: "accent" },
  videocall_set: { tone: "primary" },
  client_agency: { tone: "success" },
  event_attended: { tone: "success" },
  rejected: { tone: "danger" },
  lost: { tone: "neutral" },
  nurture: { tone: "neutral" },
};

// Порядок для фильтр-чипов и сортировки по стадии.
export const ACTIVE_STAGES: FunnelStage[] = [
  "new", "qualifying", "photo_pending", "qualified", "pitched", "videocall_set",
];

function isStage(code: string): code is FunnelStage {
  return Object.prototype.hasOwnProperty.call(STAGES, code);
}

/** Тон + название на текущем языке (неизвестный код → как «Новый»). */
export function stageMeta(code: FunnelStage): StageMeta {
  const c: FunnelStage = isStage(code) ? code : "new";
  return { label: tr(`stage.${c}` as const), tone: STAGES[c].tone };
}

/** Название этапа для показа. По-русски — подпись с сервера (как было), по-английски — из словаря;
 *  незнакомый код — серверная подпись как есть. */
export function stageName(code: string, serverLabel?: string | null): string {
  if (getLang() === "ru" && serverLabel) return serverLabel;
  if (isStage(code)) return tr(`stage.${code}` as const);
  return serverLabel || code;
}

// Классы фон/текст для каждого тона (token-driven, см. tailwind.config + index.css).
export const TONE_CLASS: Record<StageTone, string> = {
  neutral: "bg-neutral-bg text-neutral",
  info: "bg-info-bg text-info",
  accent: "bg-accent-bg text-accent-ink",
  primary: "bg-primary/10 text-primary",
  success: "bg-success-bg text-success",
  danger: "bg-danger-bg text-danger",
};
