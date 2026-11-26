// Форматирование для UI: относительное время, телефон, инициалы.

/** Относительное время «5 мин / 3 ч / 2 дн», иначе короткая дата. Русский. */
export function relativeTime(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "";
  const then = new Date(iso);
  const diffSec = Math.floor((now.getTime() - then.getTime()) / 1000);
  if (diffSec < 60) return "только что";
  const min = Math.floor(diffSec / 60);
  if (min < 60) return `${min} мин`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr} ч`;
  const days = Math.floor(hr / 24);
  if (days < 7) return `${days} дн`;
  return then.toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
}

/** Лид пишет через Telegram-бота (ключ 'tg_<user_id>'), а не в WhatsApp. */
export function isTelegramLead(phone: string | null): boolean {
  return !!phone && /^tg_\d+$/.test(phone);
}

/** 'wa_521234567890' / '+52...' → '+52 123 456 7890' (косметика, группами). */
export function formatPhone(phone: string | null): string {
  if (!phone) return "";
  // лид из Telegram-бота: ключ 'tg_<id>' — не номер телефона
  if (isTelegramLead(phone)) return `Telegram · ${phone.slice(3)}`;
  const digits = phone.replace(/\D/g, "");
  if (!digits) return phone;
  // группируем хвост по 3-3-4, префикс страны отдельно
  const tail = digits.slice(-10);
  const cc = digits.slice(0, -10);
  const grouped = tail.replace(/(\d{3})(\d{3})(\d{0,4})/, "$1 $2 $3").trim();
  return `+${cc}${cc ? " " : ""}${grouped}`.trim();
}

/** Инициалы из имени: «Maria Lopez» → «ML», иначе первая буква телефона. */
export function initials(name: string | null, phone: string): string {
  const src = (name || "").trim();
  if (src) {
    const parts = src.split(/\s+/).slice(0, 2);
    return parts.map((p) => p[0]?.toUpperCase() ?? "").join("");
  }
  const digits = phone.replace(/\D/g, "");
  return digits.slice(-2, -1) || "•";
}

/** Время сообщения «14:05» для чата. */
export function formatClock(iso: string): string {
  return new Date(iso).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
}

/** Дата-разделитель в чате: «Сегодня» / «Вчера» / «1 июля». */
export function formatDay(iso: string, now: Date = new Date()): string {
  const d = new Date(iso);
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOf(now) - startOf(d)) / 86_400_000);
  if (days === 0) return "Сегодня";
  if (days === 1) return "Вчера";
  return d.toLocaleDateString("ru-RU", { day: "numeric", month: "long" });
}

/** Превью в списке: наш ответ (бот или человек) помечаем «Мы:», сообщение лида без префикса. */
export function senderPrefix(direction: string | null): string {
  return direction === "outbound" ? "Мы: " : "";
}

/** Сколько ждёт ответа: «12 мин», «3 ч», «2 дн». */
export function waitedLabel(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "";
  const min = Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 60_000));
  if (min < 60) return `${min} мин`;
  const h = Math.floor(min / 60);
  if (h < 24) return `${h} ч`;
  return `${Math.floor(h / 24)} дн`;
}

/** Тон таймера ожидания: до 30 мин спокойно, до 2 ч внимание, дольше срочно. */
export function waitedTone(iso: string | null, now: Date = new Date()): "calm" | "warn" | "late" {
  if (!iso) return "calm";
  const min = (now.getTime() - new Date(iso).getTime()) / 60_000;
  return min < 30 ? "calm" : min < 120 ? "warn" : "late";
}

const CDMX = "America/Mexico_City";
const localTz = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone; } catch { return CDMX; } })();

/** Созвон: «сегодня 17:00», «завтра 10:00», «чт 3 дек, 12:00». Время по Мехико (звонки записаны по нему);
 *  если браузер в другом поясе — с пометкой «Мехико». */
export function callWhen(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "";
  const d = new Date(iso);
  const dayKey = (x: Date) => x.toLocaleDateString("en-CA", { timeZone: CDMX });
  const time = d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", timeZone: CDMX });
  const tomorrow = new Date(now.getTime() + 86_400_000);
  let day: string;
  if (dayKey(d) === dayKey(now)) day = "сегодня";
  else if (dayKey(d) === dayKey(tomorrow)) day = "завтра";
  else day = d.toLocaleDateString("ru-RU", { weekday: "short", day: "numeric", month: "short", timeZone: CDMX });
  return `${day}, ${time}${localTz !== CDMX ? " Мехико" : ""}`;
}

/** Строка анкеты: «42 · Abogado · CDMX» (пустые поля пропускаем). */
export function profileLine(p: { age?: number | null; profession?: string | null; city?: string | null }): string {
  return [p.age ? String(p.age) : null, p.profession, p.city].filter(Boolean).join(" · ");
}

/** Почему бот передал человеку: известные коды по-русски, остальное как есть. */
const ESCALATE: Record<string, string> = {
  call_request: "просит позвонить",
  companion_question: "спрашивает про спутницу",
  english: "пишет по-английски",
};
export function escalateLabel(reason: string | null): string | null {
  if (!reason) return null;
  return ESCALATE[reason] ?? reason;
}
