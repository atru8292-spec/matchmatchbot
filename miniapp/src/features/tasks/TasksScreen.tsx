import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { doneTask, fetchTasks } from "@/lib/api";
import { locale, useT, type Key } from "@/lib/i18n";
import { isHandler } from "@/lib/team";
import { PageHeader } from "@/components/PageHeader";
import { NewTaskDialog } from "./NewTaskDialog";
import type { TaskItem } from "@/lib/types";

type View = "today" | "overdue" | "upcoming" | "done";

export function dueLabel(iso: string | null): string {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString(locale(), { day: "numeric", month: "short", timeZone: "America/Mexico_City" });
}

// Задачи одним списком по группам: Просрочено, Сегодня, Позже (по Мехико); сделанные — отдельной кнопкой.
// Нажатие — карточка лида; кружок — сделано.
export function TasksScreen({ onOpenLead, userName }: { onOpenLead: (phone: string) => void; userName: string | null }) {
  const [adding, setAdding] = useState(false);   // «+ Задача»: выбрать человека и поставить задачу (2026-12-02)
  const t = useT();
  const [showDone, setShowDone] = useState(false);
  // «Мои» — только у тех, кто ведёт созвоны (Аня, Рита); Арина видит все задачи
  const handler = isHandler(userName);
  const [mine, setMine] = useState(handler);
  const who = mine && handler ? userName! : undefined;
  const fetchView = (v: View) => ({ queryKey: ["tasks", v, who ?? null], refetchInterval: 60_000, queryFn: () => fetchTasks(v, who) });
  const overdue = useQuery({ ...fetchView("overdue"), enabled: !showDone });
  const today = useQuery({ ...fetchView("today"), enabled: !showDone });
  const later = useQuery({ ...fetchView("upcoming"), enabled: !showDone });
  const done = useQuery({ ...fetchView("done"), enabled: showDone });
  const groups: [Key, TaskItem[] | undefined, boolean][] = showDone
    ? [["common.done", done.data, false]]
    : [["tasks.overdue", overdue.data, true], ["tasks.today", today.data, false], ["tasks.later", later.data, false]];
  const pending = showDone ? done.isPending : overdue.isPending || today.isPending || later.isPending;
  const failed = showDone ? done.isError : overdue.isError || today.isError || later.isError;
  const empty = groups.every(([, list]) => !list?.length);
  return (
    <div className="pb-6">
      <PageHeader title={t("nav.tasks")} actions={<>
        <Button size="sm" icon={<Plus size={15} />} onClick={() => setAdding(true)}>{t("tasks.add")}</Button>
        {handler && (
          <button onClick={() => setMine((m) => !m)} aria-pressed={mine}
                  className={cn("h-8 rounded-control border px-3 text-[13px] font-medium",
                                mine ? "border-primary bg-primary text-on-primary" : "border-line text-muted hover:text-ink")}>
            {t("tasks.onlyMine")}
          </button>
        )}
        <button onClick={() => setShowDone((d) => !d)} aria-pressed={showDone}
                className={cn("h-8 rounded-control border px-3 text-[13px] font-medium",
                              showDone ? "border-ink bg-ink text-paper" : "border-line text-muted hover:text-ink")}>
          {showDone ? t("tasks.showActive") : t("tasks.showDone")}
        </button>
      </>} />
      <div className="px-4 lg:px-0">
      {pending ? <div className="mt-4 space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-14 w-full rounded-card" />)}</div>
        : failed ? <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => { overdue.refetch(); today.refetch(); later.refetch(); done.refetch(); }}>{t("common.retry")}</Button>} />
        : empty ? <EmptyState title={t("tasks.none")} />
        : groups.map(([titleKey, list, late]) => list && list.length > 0 && (
          <section key={titleKey} className="mt-5">
            <h2 className={cn("pb-2 text-[13px] font-semibold", late ? "text-danger" : "text-muted")}>{t(titleKey)}: {list.length}</h2>
            <TaskList tasks={list} onOpenLead={onOpenLead} late={late} />
          </section>
        ))}
      </div>
      <NewTaskDialog open={adding} onOpenChange={setAdding} userName={userName} />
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
        <li key={task.id} className="flex items-center gap-3 px-4 py-3">
          {task.doneAt && (
            <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-success text-surface"><Check size={12} /></span>
          )}
          <button onClick={() => onOpenLead(task.phone)} className="min-w-0 flex-1 text-left">
            <span className={cn("block text-[15px] text-ink", task.doneAt && "text-muted line-through")}>{task.title}</span>
            <span className="block text-[13px] text-muted">
              {[task.leadName || t("common.leadLc"), task.dueAt ? dueLabel(task.dueAt) : null, task.assignee].filter(Boolean).join(", ")}
              {late && <span className="text-danger">{t("tasks.overdueSuffix")}</span>}
            </span>
          </button>
          {/* «Сделано» словами: пустой кружок без подписи был непонятен (на телефоне галочка не видна, 2026-11-27) */}
          {!task.doneAt && (
            <button onClick={() => done.mutate(task.id)} disabled={done.isPending && done.variables === task.id}
                    className="inline-flex h-8 shrink-0 items-center gap-1 rounded-control border border-line px-3 text-[13px] font-medium text-ink hover:border-success hover:text-success disabled:opacity-50">
              <Check size={14} /> {t("tasks.markDone")}
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}
