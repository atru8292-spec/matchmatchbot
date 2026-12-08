import { useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchCalls, fetchLeads, fetchTasks } from "@/lib/api";
import type { CallItem, Lead, TaskItem } from "@/lib/types";
import { isHandler } from "@/lib/team";

const CDMX = "America/Mexico_City";
export const dayCdmx = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: CDMX });

// «Мое»: лид, созвон или задача этого человека или пока ничьи (Рита 2026-12-08: видеть свое, а не все подряд).
// who = null — все.
const mine = (who: string | null, owner: string | null | undefined) => !who || !owner || owner === who;

// Данные «Сегодня» одним местом: тот же расчет и для экрана, и для цифры на вкладке (ключи запросов общие,
// второй раз в сеть не ходим).
export function useToday(who: string | null) {
  const waiting = useQuery({ queryKey: ["leads", "today-waiting"], queryFn: () => fetchLeads({ view: "waiting", limit: 50 }), refetchInterval: 20_000 });
  // Instagram на одобрении — отдельным запросом: не теряется, даже если последнее сообщение не от лида или прошло 7 дней
  const red = useQuery({ queryKey: ["leads", "today-red"], queryFn: () => fetchLeads({ view: "red", limit: 50 }), refetchInterval: 20_000 });
  const calls = useQuery({ queryKey: ["calls"], queryFn: fetchCalls, refetchInterval: 30_000 });
  const today = useQuery({ queryKey: ["tasks", "today", "all"], queryFn: () => fetchTasks("today"), refetchInterval: 60_000 });
  const overdue = useQuery({ queryKey: ["tasks", "overdue", "all"], queryFn: () => fetchTasks("overdue"), refetchInterval: 60_000 });

  const todayKey = dayCdmx(new Date().toISOString());
  const awaiting: CallItem[] = (calls.data?.awaitingOutcome ?? []).filter((c) => mine(who, c.assignee));
  const awaitingPhones = new Set((calls.data?.awaitingOutcome ?? []).map((c) => c.phone));
  const callsToday = (calls.data?.upcoming ?? [])
    .filter((c) => dayCdmx(c.at) === todayKey && !awaitingPhones.has(c.phone) && mine(who, c.assignee));
  const tasks: TaskItem[] = [...(overdue.data ?? []), ...(today.data ?? [])].filter((x) => mine(who, x.assignee));

  // кто ждет ответа и кто должен ответить: человек (бот передал, Instagram, ведет человек) или бот сам
  const leads: Lead[] = (waiting.data?.leads ?? []).filter((l) => mine(who, l.owner));
  const handoff = leads.filter((l) => l.escalateReason && !l.redPendiente);
  const insta = [...(red.data?.leads ?? []).filter((l) => mine(who, l.owner)), ...leads.filter((l) => l.redPendiente)]
    .filter((l, i, all) => l.redPendiente && all.findIndex((x) => x.phone === l.phone) === i);
  const reply = leads.filter((l) => !l.escalateReason && !l.redPendiente && l.mode === "manual");
  const bot = leads.filter((l) => !l.escalateReason && !l.redPendiente && l.mode !== "manual");

  const loaded = [waiting, red, calls, today, overdue].every((q) => q.data && !q.isError);
  // ждут человека прямо сейчас: итог созвона, передал бот, Instagram, ответить вручную (цифра на вкладке)
  const urgent = awaiting.length + handoff.length + insta.length + reply.length;
  return { calls, awaiting, callsToday, tasks, handoff, insta, reply, bot, loaded, urgent, todo: urgent + tasks.length };
}

// «Мои / Все» на «Сегодня»: по умолчанию «Мои» (у Ани и Риты), выбор помнится в этом браузере.
// Цифра на вкладке считает так же, как сейчас показывает экран.
const MINE_KEY = "mm_today_mine";
const MINE_EVENT = "mm-today-mine";

export function readTodayMine(): boolean {
  try { return localStorage.getItem(MINE_KEY) !== "0"; } catch { return true; }
}

export function writeTodayMine(v: boolean) {
  try { localStorage.setItem(MINE_KEY, v ? "1" : "0"); } catch { /* приватный режим: просто не помним */ }
  window.dispatchEvent(new Event(MINE_EVENT));
}

export function useTodayMine(): [boolean, (v: boolean) => void] {
  return [useSyncExternalStore(subscribe, readTodayMine, () => true), writeTodayMine];
}

function subscribe(cb: () => void) {
  window.addEventListener(MINE_EVENT, cb);
  window.addEventListener("storage", cb);
  return () => { window.removeEventListener(MINE_EVENT, cb); window.removeEventListener("storage", cb); };
}

// Чей список показываем: у Ани и Риты с «Мои» — только свое; Арина и «Все» — всё.
export function useTodayWho(userName: string | null | undefined): string | null {
  const [on] = useTodayMine();
  return on && isHandler(userName) ? userName! : null;
}
