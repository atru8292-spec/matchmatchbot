import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { StageBadge } from "@/components/ui/StageBadge";
import { fetchCalls, fetchEventGuests, fetchLeads, fetchTasks } from "@/lib/api";
import { cn } from "@/lib/cn";
import { clockTime, initials, profileLine, relativeTime, senderPrefix, waitedLabel, waitedTone } from "@/lib/format";
import type { EventGuests } from "@/lib/types";
import { locale, useT } from "@/lib/i18n";
import type { TabId } from "@/components/nav";
import { TaskList } from "@/features/tasks/TasksScreen";

const CDMX = "America/Mexico_City";
const day = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: CDMX });
const time = (iso: string) => clockTime(iso, CDMX);
const WAIT = { calm: "text-muted", warn: "text-accent-ink", late: "text-danger" } as const;

// «Сегодня»: что сделать прямо сейчас — кто ждёт ответа, итоги созвонов, созвоны дня, задачи.
// Сверху строка-сводка (ноль — зелёная галочка, как в HubSpot), ниже списки. Когда срочного нет,
// экран не пустеет: последние разговоры и ближайший ивент видны всегда (2026-11-27).
export function TodayScreen({ onOpenLead, onTab }: {
  onOpenLead: (phone: string) => void; onTab: (t: TabId) => void; userName?: string | null;
}) {
  const t = useT();
  const waiting = useQuery({ queryKey: ["leads", "today-waiting"], queryFn: () => fetchLeads({ view: "waiting", limit: 6 }), refetchInterval: 20_000 });
  const recent = useQuery({ queryKey: ["leads", "today-recent"], queryFn: () => fetchLeads({ limit: 8, sort: "recent" }), refetchInterval: 30_000 });
  const calls = useQuery({ queryKey: ["calls"], queryFn: fetchCalls, refetchInterval: 30_000 });
  const today = useQuery({ queryKey: ["tasks", "today", "all"], queryFn: () => fetchTasks("today"), refetchInterval: 60_000 });
  const overdue = useQuery({ queryKey: ["tasks", "overdue", "all"], queryFn: () => fetchTasks("overdue"), refetchInterval: 60_000 });
  const event = useQuery({ queryKey: ["event", "guests"], queryFn: fetchEventGuests, refetchInterval: 60_000 });

  const todayKey = day(new Date().toISOString());
  const awaiting = calls.data?.awaitingOutcome ?? [];
  const awaitingPhones = new Set(awaiting.map((c) => c.phone));
  const callsToday = (calls.data?.upcoming ?? []).filter((c) => day(c.at) === todayKey && !awaitingPhones.has(c.phone));
  const tasks = [...(overdue.data ?? []), ...(today.data ?? [])];
  const waitingN = waiting.data?.waiting ?? 0;
  const waitingSet = new Set((waiting.data?.leads ?? []).map((l) => l.phone));
  const recentLeads = (recent.data?.leads ?? []).filter((l) => !waitingSet.has(l.phone)).slice(0, 6);

  // цвет плитки = её смысл: розовая — срочно ответить, сливочная — отметить итог, голубая — созвоны, мятная — задачи
  const strip: { label: string; n: number | null; tab: TabId; tint: string }[] = [
    { label: t("today.sWaiting"), n: waiting.data ? waitingN : null, tab: "leads", tint: "bg-tint-blush" },
    { label: t("today.sOutcome"), n: calls.data ? awaiting.length : null, tab: "calls", tint: "bg-tint-butter" },
    { label: t("today.sCalls"), n: calls.data ? callsToday.length : null, tab: "calls", tint: "bg-tint-sky" },
    { label: t("today.sTasks"), n: today.data && overdue.data ? tasks.length : null, tab: "tasks", tint: "bg-tint-mint" },
  ];

  return (
    <div className="px-4 py-4 lg:px-0">
      <p className="text-[13px] text-muted">
        {cap(new Date().toLocaleDateString(locale(), { weekday: "long", day: "numeric", month: "long", timeZone: CDMX }))}
      </p>
      <h1 className="font-display text-[26px] font-bold tracking-tight text-ink">{t("nav.today")}</h1>

      {/* сводка одной строкой: сколько чего ждёт; ноль — «0 · нет» (галочка была непонятна, 2026-11-27) */}
      <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4 sm:gap-3">
        {strip.map((x) => (
          <button key={x.label} onClick={() => onTab(x.tab)}
                  className={cn("flex min-h-[104px] flex-col justify-between rounded-card px-4 py-3.5 text-left transition-[filter] duration-150 ease-standard hover:brightness-[0.98]",
                                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40", x.tint)}>
            <span className="text-[13px] font-medium leading-snug text-ink/75">{x.label}</span>
            {x.n == null ? <span className="h-8 w-10 animate-pulse rounded bg-surface/60" />
              : x.n === 0 ? <span className="flex items-baseline gap-2"><span className="font-display text-[34px] font-bold leading-none text-ink/35 tabnums">0</span><span className="text-[13px] text-ink/50">{t("today.none")}</span></span>
              : <span className="font-display text-[34px] font-bold leading-none text-ink tabnums">{x.n}</span>}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-x-8 lg:grid-cols-2">
        <div>
          {(waiting.data?.leads.length ?? 0) > 0 && (
            <Block title={t("today.waiting", { n: waitingN })} danger onMore={() => onTab("leads")}>
              <ul className="divide-y divide-line">
                {waiting.data!.leads.map((l) => (
                  <li key={l.phone}>
                    <button onClick={() => onOpenLead(l.phone)} className="flex w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-elevated">
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[15px] font-medium text-ink">{l.name || l.whatsappName || t("common.noName")}</span>
                        <span className="block truncate text-[13px] text-muted">{l.lastMessagePreview}</span>
                      </span>
                      <span className={cn("shrink-0 text-[13px] font-semibold tabnums", WAIT[waitedTone(l.waitingSince)])}>{waitedLabel(l.waitingSince)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </Block>
          )}

          {recentLeads.length > 0 && (
            <Block title={t("today.recent")} onMore={() => onTab("leads")}>
              <ul className="divide-y divide-line">
                {recentLeads.map((l) => (
                  <li key={l.phone}>
                    <button onClick={() => onOpenLead(l.phone)} className="flex w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-elevated">
                      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-elevated text-[12px] font-semibold text-muted">
                        {initials(l.name || l.whatsappName, l.phone)}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="flex items-baseline gap-2">
                          <span className="truncate text-[15px] font-medium text-ink">{l.name || l.whatsappName || t("common.noName")}</span>
                          <StageBadge stage={l.funnelStage} label={l.funnelStageLabel} className="shrink-0" />
                        </span>
                        <span className="block truncate text-[13px] text-muted">
                          <span className="text-ink/60">{senderPrefix(l.lastMessageDirection, l.lastMessageSender)}</span>{l.lastMessagePreview || t("leads.noMessages")}
                        </span>
                      </span>
                      <span className="shrink-0 text-[12px] text-muted tabnums">{relativeTime(l.lastMessageAt)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </Block>
          )}
        </div>

        <div>
          {event.data?.event.date && <EventBlock data={event.data} onOpen={() => onTab("event")} />}

          {awaiting.length > 0 && (
            <Block title={t("today.markOutcome", { n: awaiting.length })} danger onMore={() => onTab("calls")}>
              <ul className="divide-y divide-line">
                {awaiting.map((c) => (
                  <li key={c.phone + c.at}>
                    <button onClick={() => onOpenLead(c.phone)} className="flex w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-elevated">
                      <span className="min-w-0 flex-1 truncate text-[15px] font-medium text-ink">{c.name || t("common.noName")}</span>
                      <span className="shrink-0 text-[13px] text-muted">{c.assignee}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </Block>
          )}

          {callsToday.length > 0 && (
            <Block title={t("today.callsToday", { n: callsToday.length })} onMore={() => onTab("calls")}>
              <ul className="divide-y divide-line">
                {callsToday.map((c) => (
                  <li key={c.phone + c.at}>
                    <button onClick={() => onOpenLead(c.phone)} className="flex w-full items-center gap-4 px-4 py-2.5 text-left hover:bg-elevated">
                      <span className="w-12 shrink-0 font-display text-[16px] font-semibold text-ink tabnums">{time(c.at)}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[15px] font-medium text-ink">{c.name || t("common.noName")}</span>
                        <span className="block truncate text-[13px] text-muted">{profileLine(c)}</span>
                      </span>
                      <span className="shrink-0 text-[13px] text-muted">{c.assignee}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </Block>
          )}

          {tasks.length > 0 && (
            <section className="mt-6">
              <SectionTitle title={t("today.tasks", { n: tasks.length })} onMore={() => onTab("tasks")} />
              <TaskList tasks={tasks} onOpenLead={onOpenLead} />
            </section>
          )}
        </div>
      </div>
    </div>
  );
}

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

// Ближайший ивент: дата, место, сколько идёт (из N мест, если число задано)
function EventBlock({ data, onOpen }: { data: EventGuests; onOpen: () => void }) {
  const t = useT();
  const ev = data.event;
  const d = new Date(`${ev.date}T12:00:00`);
  const pct = ev.capacity ? Math.min(100, Math.round((data.taken / ev.capacity) * 100)) : 0;
  return (
    <Block title={t("today.event")} onMore={onOpen}>
      <button onClick={onOpen} className="flex w-full items-center gap-4 px-4 py-3 text-left hover:bg-elevated">
        <span className="grid h-14 w-14 shrink-0 place-items-center rounded-[10px] bg-primary/10 text-primary">
          <span className="text-center leading-none">
            <span className="block font-display text-[22px] font-semibold tabnums">{ev.date.slice(8, 10)}</span>
            <span className="mt-0.5 block text-[11px] font-semibold uppercase">{d.toLocaleDateString(locale(), { month: "short", timeZone: CDMX }).replace(".", "")}</span>
          </span>
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[15px] font-medium text-ink">{cap(d.toLocaleDateString(locale(), { weekday: "long", timeZone: CDMX }))}{ev.address ? ` · ${ev.address}` : ""}</span>
          <span className="mt-0.5 block text-[13px] text-muted">
            {ev.capacity ? t("today.eventSeats", { n: data.taken, cap: ev.capacity }) : t("today.eventGoing", { n: data.taken })}
            {data.counts.maybe ? ` · ${t("today.eventMaybe", { n: data.counts.maybe })}` : ""}
          </span>
          {ev.capacity ? (
            <span className="mt-2 block h-1.5 overflow-hidden rounded-full bg-elevated">
              <span className="block h-full rounded-full bg-primary" style={{ width: `${pct}%` }} />
            </span>
          ) : null}
        </span>
      </button>
    </Block>
  );
}

function SectionTitle({ title, danger, onMore }: { title: string; danger?: boolean; onMore?: () => void }) {
  const t = useT();
  return (
    <div className="flex items-center justify-between pb-2">
      <h2 className={cn("text-[13px] font-semibold", danger ? "text-danger" : "text-muted")}>{title}</h2>
      {onMore && <button onClick={onMore} className="inline-flex items-center text-[13px] text-muted hover:text-ink">{t("common.allLc")} <ChevronRight size={14} /></button>}
    </div>
  );
}

function Block({ title, danger, onMore, children }: { title: string; danger?: boolean; onMore?: () => void; children: React.ReactNode }) {
  return (
    <section className="mt-6">
      <SectionTitle title={title} danger={danger} onMore={onMore} />
      <div className="overflow-hidden rounded-card border border-line bg-surface">{children}</div>
    </section>
  );
}
