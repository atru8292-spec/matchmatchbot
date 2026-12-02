// Вердикт Vision → ключ подписи (словарь i18n) + тон (бейдж на превью фото). Общий для
// PhotoGallery (вкладка Профиль) и PhotoMessageBubble (фото в ленте Истории).
import type { Key } from "./i18n";

export const VERDICT: Record<string, { labelKey: Key; cls: string }> = {
  ok: { labelKey: "verdict.ok", cls: "bg-success-bg text-success" },
  payment_ok: { labelKey: "verdict.payment_ok", cls: "bg-success-bg text-success" },
  reject: { labelKey: "verdict.reject", cls: "bg-danger-bg text-danger" },
  manual: { labelKey: "verdict.manual", cls: "bg-accent-bg text-accent-ink" },
  // бот попросил другое фото (дети, женщина, размыто). Без подписи выглядело как одобренное (Рита 2026-12-02)
  retry: { labelKey: "verdict.retry", cls: "bg-danger-bg text-danger" },
};

// Фото, которое бот не принял: не показываем его как фото лида (аватар, подготовка к звонку)
export const isRejectedPhoto = (verdict?: string | null) => verdict === "retry" || verdict === "reject";
