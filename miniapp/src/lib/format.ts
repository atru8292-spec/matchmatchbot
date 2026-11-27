// Форматирование для UI: относительное время, телефон, инициалы.
// Язык — из стора i18n (getLang/locale/tr), читается в момент вызова.
import { locale, tr, type Key } from "./i18n";

/** Относительное время «5 мин / 3 ч / 2 дн», иначе короткая дата. На текущем языке. */
export function relativeTime(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "";
  const then = new Date(iso);
  const diffSec = Math.floor((now.getTime() - then.getTime()) / 1000);
  if (diffSec < 60) return tr("time.justNow");
  const min = Math.floor(diffSec / 60);
  if (min < 60) return tr("unit.min", { n: min });
  const hr = Math.floor(min / 60);
  if (hr < 24) return tr("unit.h", { n: hr });
  const days = Math.floor(hr / 24);
  if (days < 7) return tr("unit.d", { n: days });
  return then.toLocaleDateString(locale(), { day: "numeric", month: "short" });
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
  // только буквы: у имён с эмодзи «😎 Bryan» p[0] — половинка эмодзи («�»), её не берём
  const words = (name || "").split(/\s+/).map((w) => w.match(/\p{L}/u)?.[0]).filter(Boolean) as string[];
  if (words.length) return words.slice(0, 2).join("").toUpperCase();
  const digits = phone.replace(/\D/g, "");
  return digits.slice(-2) || "•";
}

/** Время «14:05» (24 часа и в английском — колонки времени рассчитаны на 5 символов). */
export function clockTime(iso: string, timeZone?: string): string {
  return new Date(iso).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone });
}

/** Время сообщения «14:05» для чата. */
export function formatClock(iso: string): string {
  return clockTime(iso);
}

/** Дата-разделитель в чате: «Сегодня» / «Вчера» / «1 июля». */
export function formatDay(iso: string, now: Date = new Date()): string {
  const d = new Date(iso);
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOf(now) - startOf(d)) / 86_400_000);
  if (days === 0) return tr("time.today");
  if (days === 1) return tr("time.yesterday");
  return d.toLocaleDateString(locale(), { day: "numeric", month: "long" });
}

/** Превью в списке: кто написал — «Бот:», имя из команды или «Человек:»; сообщение лида без префикса.
 *  («Мы:» было непонятно, кто именно — бот или человек, 2026-11-27.) */
export function senderPrefix(direction: string | null, sender?: string | null, author?: string | null): string {
  if (direction !== "outbound") return "";
  if (sender === "anna") return tr("format.bot");
  return author ? `${author}: ` : tr("format.manager");
}

/** Сколько ждёт ответа: «12 мин», «3 ч», «2 дн». */
export function waitedLabel(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "";
  const min = Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 60_000));
  if (min < 60) return tr("unit.min", { n: min });
  const h = Math.floor(min / 60);
  if (h < 24) return tr("unit.h", { n: h });
  return tr("unit.d", { n: Math.floor(h / 24) });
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
  const time = clockTime(iso, CDMX);
  const tomorrow = new Date(now.getTime() + 86_400_000);
  let day: string;
  if (dayKey(d) === dayKey(now)) day = tr("time.todayLc");
  else if (dayKey(d) === dayKey(tomorrow)) day = tr("time.tomorrowLc");
  else day = d.toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short", timeZone: CDMX });
  return `${day}, ${time}${localTz !== CDMX ? ` ${tr("time.mexico")}` : ""}`;
}

/** Строка анкеты: «42 · Abogado · CDMX» (пустые поля пропускаем). */
/** «42 года, Abogado, CDMX»: через запятую, возраст словами (строка через «·» — шаблон, владелица 2026-11-27). */
export function profileLine(p: { age?: number | null; profession?: string | null; city?: string | null }): string {
  return [p.age ? ageLabel(p.age) : null, p.profession, p.city].filter(Boolean).join(", ");
}

/** 1 год, 2 года, 5 лет, 21 год; по-английски 42 y.o. */
export function ageLabel(n: number): string {
  if (locale().startsWith("en")) return `${n} y.o.`;
  const m10 = n % 10, m100 = n % 100;
  const w = m10 === 1 && m100 !== 11 ? "год" : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? "года" : "лет";
  return `${n} ${w}`;
}

/** Почему бот передал человеку: известные коды — словами на текущем языке, остальное как есть. */
const ESCALATE: Record<string, Key> = {
  call_request: "esc.call_request",
  companion_question: "esc.companion_question",
  english: "esc.english",
};
export function escalateLabel(reason: string | null): string | null {
  if (!reason) return null;
  return ESCALATE[reason] ? tr(ESCALATE[reason]) : reason;
}

/** Ссылка на профиль, присланный вместо фото: «@ник» — Instagram, ссылка — как есть (как escalation.red_url). */
export function socialUrl(red: string | null | undefined): string | null {
  const r = (red || "").trim();
  if (/^@[A-Za-z0-9_.]{2,30}$/.test(r)) return `https://instagram.com/${r.slice(1)}`;
  if (/^(https?:\/\/)?(www\.)?(instagram\.com|facebook\.com|fb\.com|tiktok\.com)\/\S+$/i.test(r)) return /^https?:/i.test(r) ? r : `https://${r}`;
  return null;
}

/** Срок задачи «через N дней, 18:00 по Мехико» — без пояса: сервер (_parse_when) читает его как Мехико.
 *  Не по часам устройства: у Ани и Риты телефон может стоять в другом поясе. */
export function dueInDaysCdmx(days: number): string {
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "America/Mexico_City" });   // ГГГГ-ММ-ДД
  const d = new Date(`${today}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return `${d.toISOString().slice(0, 10)}T18:00:00`;
}
