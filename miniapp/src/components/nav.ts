import { Archive, BarChart3, BellRing, Bot, CalendarClock, CalendarHeart, CircleUserRound, Clock, Handshake, Link2, ListTodo, Menu, Sun, UserCheck, Users } from "lucide-react";
import type { Key } from "@/lib/i18n";

// Разделы CRM. Главные — каждый день (нижнее меню телефона и верх бокового меню), остальные — в «Ещё».
export type TabId =
  | "today" | "leads" | "deals" | "calls" | "tasks" | "event" | "more"
  | "clients" | "archive" | "stats" | "links" | "followups" | "bot" | "schedule" | "account";

// labelKey — ключ словаря i18n; label — готовая подпись поверх ключа (напр. имя в «Аккаунт»).
export interface NavItem { id: TabId; labelKey: Key; label?: string; icon: typeof Users }

// Компьютер: всё главное сразу в меню. Телефон: Сегодня, Все люди, Лиды, Созвоны и «Ещё».
export const MAIN: NavItem[] = [
  { id: "today", labelKey: "nav.today", icon: Sun },
  { id: "leads", labelKey: "nav.leads", icon: Users },
  { id: "deals", labelKey: "nav.deals", icon: Handshake },
  { id: "calls", labelKey: "nav.calls", icon: CalendarClock },
  { id: "tasks", labelKey: "nav.tasks", icon: ListTodo },
  { id: "followups", labelKey: "nav.followups", icon: BellRing },   // наверху, чтобы было видно (2026-12-02)
  { id: "event", labelKey: "nav.event", icon: CalendarHeart },
];
// Рита 2026-12-08: доска «Лиды» каждый день, а «Задачи» есть на «Сегодня» — их в «Ещё»
export const PHONE_MAIN: TabId[] = ["today", "leads", "deals", "calls"];

export const MORE: NavItem = { id: "more", labelKey: "nav.more", icon: Menu };

export const SECONDARY: NavItem[] = [
  { id: "stats", labelKey: "nav.stats", icon: BarChart3 },
  { id: "clients", labelKey: "nav.clients", icon: UserCheck },
  { id: "archive", labelKey: "nav.archive", icon: Archive },   // старые лиды WhatsApp (2026-11-29)
  { id: "links", labelKey: "nav.links", icon: Link2 },
  { id: "bot", labelKey: "nav.bot", icon: Bot },
  { id: "schedule", labelKey: "nav.schedule", icon: Clock },
];
// «Тест-чат» убран из меню (владелица 2026-11-26); экран TestChatScreen в коде остался, в меню его нет

export const ACCOUNT: NavItem = { id: "account", labelKey: "nav.account", icon: CircleUserRound };

export const ALL_TABS: TabId[] = [...MAIN.map((t) => t.id), "more", ...SECONDARY.map((t) => t.id), "account"];

// на телефоне всё, чего нет в нижнем меню, живёт в «Ещё» (и Ивент тоже)
export const isSecondary = (t: TabId) => !PHONE_MAIN.includes(t);
