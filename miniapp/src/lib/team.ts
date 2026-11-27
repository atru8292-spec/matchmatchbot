// Кто ведёт лидов и созвоны: Аня и Рита (как gcal.ASSIGNEES на сервере). Арина созвоны не ведёт
// (владелица 2026-11-27: «меня убери, я не веду созвоны») — в CRM она есть, но не в выборе «Кто ведёт».
export const HANDLERS = ["Аня", "Рита"] as const;
export const isHandler = (name: string | null | undefined): boolean => !!name && (HANDLERS as readonly string[]).includes(name);
