import { BarChart3, Bot, CalendarClock, CalendarHeart, CircleUserRound, Clock, ListTodo, Menu, Sun, UserCheck, Users } from "lucide-react";

// Разделы CRM. Главные — каждый день (нижнее меню телефона и верх бокового меню), остальные — в «Ещё».
export type TabId =
  | "today" | "leads" | "calls" | "tasks" | "event" | "more"
  | "clients" | "stats" | "bot" | "schedule" | "account";

export interface NavItem { id: TabId; label: string; icon: typeof Users }

// Компьютер: всё главное сразу в меню. Телефон: Сегодня, Лиды, Созвоны, Задачи и «Ещё».
export const MAIN: NavItem[] = [
  { id: "today", label: "Сегодня", icon: Sun },
  { id: "leads", label: "Лиды", icon: Users },
  { id: "calls", label: "Созвоны", icon: CalendarClock },
  { id: "tasks", label: "Задачи", icon: ListTodo },
  { id: "event", label: "Ивент", icon: CalendarHeart },
];
export const PHONE_MAIN: TabId[] = ["today", "leads", "calls", "tasks"];

export const MORE: NavItem = { id: "more", label: "Ещё", icon: Menu };

export const SECONDARY: NavItem[] = [
  { id: "stats", label: "Отчёты", icon: BarChart3 },
  { id: "clients", label: "Клиенты", icon: UserCheck },
  { id: "bot", label: "Бот", icon: Bot },
  { id: "schedule", label: "Часы созвонов", icon: Clock },
];
// «Тест-чат» убран из меню (владелица 2026-11-26); экран TestChatScreen в коде остался, в меню его нет

export const ACCOUNT: NavItem = { id: "account", label: "Аккаунт", icon: CircleUserRound };

export const ALL_TABS: TabId[] = [...MAIN.map((t) => t.id), "more", ...SECONDARY.map((t) => t.id), "account"];

// на телефоне всё, чего нет в нижнем меню, живёт в «Ещё» (и Ивент тоже)
export const isSecondary = (t: TabId) => !PHONE_MAIN.includes(t);
