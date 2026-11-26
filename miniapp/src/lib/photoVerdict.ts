// Вердикт Vision → ключ подписи (словарь i18n) + тон (бейдж на превью фото). Общий для
// PhotoGallery (вкладка Профиль) и PhotoMessageBubble (фото в ленте Истории).
import type { Key } from "./i18n";

export const VERDICT: Record<string, { labelKey: Key; cls: string }> = {
  ok: { labelKey: "verdict.ok", cls: "bg-success-bg text-success" },
  payment_ok: { labelKey: "verdict.payment_ok", cls: "bg-success-bg text-success" },
  reject: { labelKey: "verdict.reject", cls: "bg-danger-bg text-danger" },
  manual: { labelKey: "verdict.manual", cls: "bg-accent-bg text-accent-ink" },
};
