// Подписи и лейблы для единого таймлайна карточки лида (на текущем языке интерфейса).
import { tr, type Key } from "./i18n";
import { stageMeta } from "./stages";
import type { FunnelStage, MessageSender, TimelineAction } from "./types";

// Подпись исходящего: авто-ответ → «Бот»; ручной → кто из команды написал (Арина / Аня / Рита),
// если неизвестно — «Человек». Входящее (сам лид) — без подписи.
export function messageAuthor(sender: MessageSender, author?: string | null): string | null {
  if (sender === "anna") return tr("tl.bot");
  if (sender === "manager") return author || tr("tl.manual");
  return null; // lead
}

// Текст системной строки смены стадии: «Стадия: Общаемся → Узнал цену».
export function stageChangeText(from: FunnelStage | null, to: FunnelStage): string {
  const toLabel = stageMeta(to).label;
  if (!from) return tr("tl.stage", { to: toLabel });
  return tr("tl.stageChange", { from: stageMeta(from).label, to: toLabel });
}

// Ключ словаря для системной строки действия менеджера.
const ACTION_KEY: Record<TimelineAction, Key> = {
  takeover: "tl.takeover",
  release: "tl.release",
  stop: "tl.stop",
  resume: "tl.resume",
  client_add: "tl.client_add",
  client_remove: "tl.client_remove",
  red_ok: "tl.red_ok",
  red_foto: "tl.red_foto",
};

// Текст системной строки действия менеджера.
export function actionText(action: TimelineAction): string {
  const key = ACTION_KEY[action];
  return key ? tr(key) : action; // незнакомое действие с сервера — код как есть
}
