import { BarChart3, Bot, CalendarClock, CalendarHeart, CircleUserRound, Clock, Menu, UserCheck, Users } from "lucide-react";

// Разделы CRM. Главные — каждый день (нижнее меню телефона и верх бокового меню), остальные — в «Ещё».
export type TabId =
  | "leads" | "calls" | "event" | "more"
  | "clients" | "stats" | "bot" | "schedule" | "account";

export interface NavItem { id: TabId; label: string; icon: typeof Users }

export const MAIN: NavItem[] = [
  { id: "leads", label: "Лиды", icon: Users },
  { id: "calls", label: "Созвоны", icon: CalendarClock },
  { id: "event", label: "Ивент", icon: CalendarHeart },
];

export const MORE: NavItem = { id: "more", label: "Ещё", icon: Menu };

export const SECONDARY: NavItem[] = [
  { id: "clients", label: "Клиенты", icon: UserCheck },
  { id: "stats", label: "Статистика", icon: BarChart3 },
  { id: "bot", label: "Бот", icon: Bot },
  { id: "schedule", label: "Часы созвонов", icon: Clock },
];
// «Тест-чат» убран из меню (владелица 2026-11-26); экран TestChatScreen в коде остался, в меню его нет

export const ACCOUNT: NavItem = { id: "account", label: "Аккаунт", icon: CircleUserRound };

export const ALL_TABS: TabId[] = [...MAIN.map((t) => t.id), "more", ...SECONDARY.map((t) => t.id), "account"];

export const isSecondary = (t: TabId) => t === "more" || t === "account" || SECONDARY.some((s) => s.id === t);
