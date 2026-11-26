import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { fetchCalls, fetchLeads, fetchTasks } from "@/lib/api";
import { cn } from "@/lib/cn";
import { clockTime, profileLine, waitedLabel, waitedTone } from "@/lib/format";
import { locale, useT } from "@/lib/i18n";
import type { TabId } from "@/components/nav";
import { TaskList } from "@/features/tasks/TasksScreen";

const CDMX = "America/Mexico_City";
const day = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: CDMX });
const time = (iso: string) => clockTime(iso, CDMX);
const WAIT = { calm: "text-muted", warn: "text-accent-ink", late: "text-danger" } as const;

// «Сегодня»: что сделать прямо сейчас — кто ждёт ответа, созвоны дня, итоги, задачи.
export function TodayScreen({ onOpenLead, onTab, userName }: {
  onOpenLead: (phone: string) => void; onTab: (t: TabId) => void; userName: string | null;
}) {
  const t = useT();
  const waiting = useQuery({ queryKey: ["leads", "today-waiting"], queryFn: () => fetchLeads({ view: "waiting", limit: 6 }), refetchInterval: 20_000 });
  const calls = useQuery({ queryKey: ["calls"], queryFn: fetchCalls, refetchInterval: 30_000 });
  const today = useQuery({ queryKey: ["tasks", "today", "all"], queryFn: () => fetchTasks("today"), refetchInterval: 60_000 });
  const overdue = useQuery({ queryKey: ["tasks", "overdue", "all"], queryFn: () => fetchTasks("overdue"), refetchInterval: 60_000 });

  const todayKey = day(new Date().toISOString());
  const awaiting = calls.data?.awaitingOutcome ?? [];
  const awaitingPhones = new Set(awaiting.map((c) => c.phone));
  const callsToday = (calls.data?.upcoming ?? []).filter((c) => day(c.at) === todayKey && !awaitingPhones.has(c.phone));
  const tasks = [...(overdue.data ?? []), ...(today.data ?? [])];
  const nothing = !waiting.isPending && !calls.isPending && (waiting.data?.leads.length ?? 0) === 0
    && callsToday.length === 0 && awaiting.length === 0 && tasks.length === 0;

  return (
    <div className="px-4 py-4">
      <h1 className="text-xl text-ink">{t("nav.today")}</h1>
      <p className="text-[14px] text-muted">
        {new Date().toLocaleDateString(locale(), { weekday: "long", day: "numeric", month: "long", timeZone: CDMX })}
      </p>
      {nothing && <p className="mt-8 text-[15px] text-muted">{userName ? t("today.allDoneNamed", { name: userName }) : t("today.allDone")}</p>}

      {/* компьютер: слева кто ждёт ответа, справа итоги, созвоны и задачи (ревью 2026-11-27) */}
      <div className="grid gap-x-8 lg:grid-cols-2">
        <div>
      {(waiting.data?.leads.length ?? 0) > 0 && (
        <Block title={t("today.waiting", { n: waiting.data!.waiting })} danger onMore={() => onTab("leads")}>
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

        </div>
        <div>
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
