import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { doneTask, fetchTasks } from "@/lib/api";
import { locale, useT, type Key } from "@/lib/i18n";
import type { TaskItem } from "@/lib/types";

type View = "today" | "overdue" | "upcoming" | "done";
const VIEWS: [View, Key][] = [["today", "time.today"], ["overdue", "tasks.overdue"], ["upcoming", "tasks.upcoming"], ["done", "common.done"]];

export function dueLabel(iso: string | null): string {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString(locale(), { day: "numeric", month: "short", timeZone: "America/Mexico_City" });
}

// Задачи: по дням (по Мехико). Нажатие — карточка лида; кружок — сделано.
export function TasksScreen({ onOpenLead, userName }: { onOpenLead: (phone: string) => void; userName: string | null }) {
  const t = useT();
  const [view, setView] = useState<View>("today");
  const [mine, setMine] = useState(Boolean(userName));
  const q = useQuery({ queryKey: ["tasks", view, mine ? userName : null], refetchInterval: 60_000,
                       queryFn: () => fetchTasks(view, mine && userName ? userName : undefined) });
  return (
    <div className="px-4 py-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl text-ink">{t("nav.tasks")}</h1>
        {userName && (
          <button onClick={() => setMine((m) => !m)} aria-pressed={mine}
                  className={cn("h-7 rounded-full border px-3 text-[13px] font-medium",
                                mine ? "border-primary bg-primary text-on-primary" : "border-line text-muted hover:text-ink")}>
            {t("tasks.onlyMine")}
          </button>
        )}
      </div>
      <div role="tablist" className="mt-4 grid grid-cols-4 gap-1 rounded-control bg-elevated p-1">
        {VIEWS.map(([v, labelKey]) => (
          <button key={v} role="tab" aria-selected={view === v} onClick={() => setView(v)}
                  className={cn("h-9 rounded-[0.5rem] text-[13px] font-medium transition-colors duration-150 ease-standard",
                                view === v ? "bg-surface text-ink shadow-soft" : "text-muted hover:text-ink")}>
            {t(labelKey)}
          </button>
        ))}
      </div>
      <div className="mt-4">
        {q.isPending ? <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-14 w-full rounded-card" />)}</div>
          : q.isError ? <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => q.refetch()}>{t("common.retry")}</Button>} />
          : q.data!.length === 0 ? <EmptyState title={view === "overdue" ? t("tasks.noneOverdue") : t("tasks.none")} />
          : <TaskList tasks={q.data!} onOpenLead={onOpenLead} late={view === "overdue"} />}
      </div>
    </div>
  );
}

export function TaskList({ tasks, onOpenLead, late }: { tasks: TaskItem[]; onOpenLead: (phone: string) => void; late?: boolean }) {
  const t = useT();
  const qc = useQueryClient();
  const done = useMutation({
    mutationFn: (id: number) => doneTask(id),
    onSettled: () => { qc.invalidateQueries({ queryKey: ["tasks"] }); qc.invalidateQueries({ queryKey: ["lead"] }); },
  });
  return (
    <ul className="divide-y divide-line rounded-card border border-line bg-surface">
      {tasks.map((task) => (
        <li key={task.id} className="flex items-start gap-3 px-4 py-3">
          {task.doneAt ? (
            <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-success text-surface"><Check size={12} /></span>
          ) : (
            <button onClick={() => done.mutate(task.id)} aria-label={t("common.done")}
                    className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full border border-line text-transparent hover:border-success hover:text-success">
              <Check size={12} />
            </button>
          )}
          <button onClick={() => onOpenLead(task.phone)} className="min-w-0 flex-1 text-left">
            <span className={cn("block text-[15px] text-ink", task.doneAt && "text-muted line-through")}>{task.title}</span>
            <span className="block text-[13px] text-muted">
              {[task.leadName || t("common.leadLc"), task.dueAt ? dueLabel(task.dueAt) : null, task.assignee].filter(Boolean).join(" · ")}
              {late && <span className="text-danger">{t("tasks.overdueSuffix")}</span>}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}
