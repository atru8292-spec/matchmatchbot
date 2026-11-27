import { HANDLERS } from "@/lib/team";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, Check, ChevronDown, ClipboardList, Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { addTask, doneTask, setOwner } from "@/lib/api";
import { callWhen, dueInDaysCdmx } from "@/lib/format";
import { locale, useT, type Key } from "@/lib/i18n";
import type { LeadDetail, TimelineItem } from "@/lib/types";
import { OutcomeDialog, PrepDialog, UploadRecording } from "@/features/calls/callUi";
import { LeadAbout, LeadContacts } from "./LeadProfile";
import { DealsBlock } from "@/features/deals/DealsBlock";

// Имена — это значения поля owner на сервере (данные), не переводим.
const TEAM = HANDLERS;   // кто ведёт: Аня и Рита (lib/team.ts)

// Разделы под анкетой: если раздел не влез в экран, его название в полоске «Ниже: …» внизу колонки
// (владелица 2026-11-27: «непонятно, что листать надо»).
const SECTIONS: { id: string; label: Key }[] = [
  { id: "call", label: "common.call" }, { id: "tasks", label: "nav.tasks" }, { id: "deals", label: "deal.title" },
  { id: "owner", label: "side.owner" }, { id: "contacts", label: "prof.contacts" },
];

// Ближайший предок с прокруткой: на компьютере колонка, на телефоне вкладка «О нем».
function scrollParent(el: HTMLElement | null): HTMLElement | null {
  for (let p = el?.parentElement; p; p = p.parentElement) {
    const o = getComputedStyle(p).overflowY;
    if (o === "auto" || o === "scroll") return p;
  }
  return null;
}

// Какие разделы целиком ниже видимой части (верх раздела под нижним краем, с запасом на саму полоску).
function useHiddenBelow(root: React.RefObject<HTMLDivElement>): string[] {
  const [below, setBelow] = useState<string[]>([]);
  useEffect(() => {
    const el = root.current;
    if (!el) return;
    const scroller = scrollParent(el);
    const check = () => {
      const bottom = scroller ? scroller.getBoundingClientRect().bottom : window.innerHeight;
      const hidden = Array.from(el.querySelectorAll<HTMLElement>("[data-sec]"))
        .filter((s) => s.getBoundingClientRect().top > bottom - 44)
        .map((s) => s.dataset.sec as string);
      setBelow((prev) => (prev.join() === hidden.join() ? prev : hidden));
    };
    check();
    const target: HTMLElement | Window = scroller ?? window;
    target.addEventListener("scroll", check, { passive: true });
    window.addEventListener("resize", check);
    const ro = new ResizeObserver(check);
    ro.observe(el);
    return () => { target.removeEventListener("scroll", check); window.removeEventListener("resize", check); ro.disconnect(); };
  }, [root]);
  return below;
}

// Правая колонка карточки (на телефоне вкладка «О нем»): сначала анкета (кто он), потом созвон,
// задачи, сделки, кто ведет, контакты.
export function LeadSide({ lead }: { lead: LeadDetail }) {
  const t = useT();
  const ref = useRef<HTMLDivElement>(null);
  const below = useHiddenBelow(ref);
  const jump = () => {
    const first = ref.current?.querySelector<HTMLElement>(`[data-sec="${below[0]}"]`);
    const calm = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    first?.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" });
  };
  return (
    <div ref={ref} className="space-y-5">
      <LeadAbout lead={lead} />
      <div data-sec="call" className="scroll-mt-3"><CallBlock lead={lead} /></div>
      <div data-sec="tasks" className="scroll-mt-3"><TasksBlock lead={lead} /></div>
      <div data-sec="deals" className="scroll-mt-3"><DealsBlock lead={lead} /></div>
      <div data-sec="owner" className="scroll-mt-3"><OwnerBlock lead={lead} /></div>
      <div data-sec="contacts" className="scroll-mt-3"><LeadContacts lead={lead} /></div>
      {below.length > 0 && (
        <div className="sticky bottom-0 z-10 !mt-0">
          <div className="pointer-events-none h-8 bg-gradient-to-t from-surface to-transparent" />
          <div className="bg-surface pb-1">
            <button onClick={jump}
                    className="flex w-full items-center justify-center gap-1.5 rounded-control border border-line bg-surface px-3 py-2 text-[13px] font-medium text-ink hover:border-ink/25">
              <ChevronDown size={15} className="shrink-0 text-muted" />
              <span className="truncate">{t("side.below", { list: SECTIONS.filter((s) => below.includes(s.id)).map((s) => t(s.label)).join(", ") })}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function CallBlock({ lead }: { lead: LeadDetail }) {
  const t = useT();
  const [prep, setPrep] = useState(false);
  const [outcome, setOutcome] = useState(false);
  const future = lead.videocallAt && new Date(lead.videocallAt).getTime() > Date.now();
  if (lead.pendingOutcome) {
    return (
      <section>
        <h2 className="pb-1.5 text-[13px] font-semibold text-muted">{t("common.call")}</h2>
        <p className="text-[14px] font-medium text-danger">{t("card.pendingOutcome")}</p>
        {lead.videocallAt && <p className="text-[13px] text-muted">{callWhen(lead.videocallAt)}{lead.videocallAssignee ? `, ${lead.videocallAssignee}` : ""}</p>}
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={() => setOutcome(true)}>{t("common.outcome")}</Button>
          <UploadRecording phone={lead.phone} callAt={lead.videocallAt} />
        </div>
        <OutcomeDialog phone={lead.phone} open={outcome} onOpenChange={setOutcome} />
      </section>
    );
  }
  return (
    <section>
      <h2 className="pb-1.5 text-[13px] font-semibold text-muted">{t("common.call")}</h2>
      {future ? (
        <>
          <p className="flex items-center gap-2 text-[15px] font-medium text-ink">
            <CalendarClock size={16} className="text-primary" /> {callWhen(lead.videocallAt)}
          </p>
          {lead.videocallAssignee && <p className="text-[13px] text-muted">{t("common.handledBy", { name: lead.videocallAssignee })}</p>}
          <div className="mt-2.5">
            <Button variant="secondary" size="sm" icon={<ClipboardList size={15} />} onClick={() => setPrep(true)}>{t("common.prep")}</Button>
          </div>
          <PrepDialog phone={lead.phone} open={prep} onOpenChange={setPrep} />
        </>
      ) : (
        <div className="space-y-2">
          <p className="text-[14px] text-muted">{t("side.notScheduled")}</p>
          <UploadRecording phone={lead.phone} label={t("side.uploadCallRec")} />
        </div>
      )}
    </section>
  );
}

function OwnerBlock({ lead }: { lead: LeadDetail }) {
  const t = useT();
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: (owner: string | null) => setOwner(lead.phone, owner),
    onMutate: (owner) => {
      const prev = qc.getQueryData<LeadDetail>(["lead", lead.phone]);
      if (prev) qc.setQueryData<LeadDetail>(["lead", lead.phone], { ...prev, owner });
      return { prev };
    },
    onError: (_e, _v, ctx) => { if (ctx?.prev) qc.setQueryData(["lead", lead.phone], ctx.prev); },
    onSettled: () => qc.invalidateQueries({ queryKey: ["leads"] }),
  });
  return (
    <section>
      <h2 className="pb-1.5 text-[13px] font-semibold text-muted">
        {t("side.owner")}{!lead.owner && lead.videocallAssignee ? t("side.ownerCall", { name: lead.videocallAssignee }) : ""}
      </h2>
      <div className="flex gap-1.5">
        {TEAM.map((n) => {
          const on = lead.owner === n;
          return (
            <button key={n} onClick={() => m.mutate(on ? null : n)} aria-pressed={on}
                    className={cn("h-8 rounded-control border px-3 text-[13px] font-medium transition-colors duration-150 ease-standard",
                                  on ? "border-primary bg-primary text-on-primary" : "border-line bg-surface text-muted hover:text-ink")}>
              {n}
            </button>
          );
        })}
      </div>
    </section>
  );
}

const DUE: { labelKey: Key; days: number }[] = [
  { labelKey: "time.today", days: 0 }, { labelKey: "time.tomorrow", days: 1 }, { labelKey: "due.in3", days: 3 }, { labelKey: "due.week", days: 7 },
];

const dueAt = dueInDaysCdmx;   // 18:00 по Мехико

function TasksBlock({ lead }: { lead: LeadDetail }) {
  const t = useT();
  const qc = useQueryClient();
  const tasks = lead.timeline.filter((i): i is Extract<TimelineItem, { kind: "task" }> => i.kind === "task" && !i.doneAt);
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState("");
  const [days, setDays] = useState(1);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["lead", lead.phone] }); qc.invalidateQueries({ queryKey: ["tasks"] }); };
  const addM = useMutation({
    mutationFn: () => addTask(lead.phone, { title: title.trim(), dueAt: dueAt(days), assignee: lead.owner }),
    onSuccess: () => { setTitle(""); setAdding(false); refresh(); },
  });
  const doneM = useMutation({ mutationFn: (id: number) => doneTask(id), onSuccess: refresh });
  return (
    <section>
      <div className="flex items-center justify-between pb-1.5">
        <h2 className="text-[13px] font-semibold text-muted">{t("nav.tasks")}</h2>
        {!adding && (
          <button onClick={() => setAdding(true)} className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline">
            <Plus size={14} /> {t("common.add")}
          </button>
        )}
      </div>
      {tasks.length === 0 && !adding && <p className="text-[14px] text-muted">{t("common.none")}</p>}
      <ul className="space-y-1">
        {tasks.map((task) => {
          const id = Number(task.id.replace(/\D/g, ""));
          const late = task.dueAt && new Date(task.dueAt).getTime() < Date.now();
          return (
            <li key={task.id} className="flex items-center gap-2.5">
              <span className="min-w-0 flex-1 text-[14px] leading-snug text-ink">
                {task.title}
                {task.dueAt && <span className={cn("ml-1.5 text-[12px]", late ? "text-danger" : "text-muted")}>
                  {new Date(task.dueAt).toLocaleDateString(locale(), { day: "numeric", month: "short" })}
                </span>}
              </span>
              {/* «Сделано» словами, а не пустой кружок (2026-11-27) */}
              <button onClick={() => doneM.mutate(id)}
                      className="inline-flex h-7 shrink-0 items-center gap-1 rounded-control border border-line px-2.5 text-[12px] font-medium text-ink hover:border-success hover:text-success">
                <Check size={13} /> {t("tasks.markDone")}
              </button>
            </li>
          );
        })}
      </ul>
      {adding && (
        <form onSubmit={(e) => { e.preventDefault(); if (title.trim()) addM.mutate(); }} className="mt-1 space-y-2">
          <input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("side.whatToDo")}
                 className="h-10 w-full rounded-control border border-line bg-paper px-3 text-[14px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" />
          <div className="flex flex-wrap gap-1.5">
            {DUE.map((d) => (
              <button type="button" key={d.days} onClick={() => setDays(d.days)} aria-pressed={days === d.days}
                      className={cn("h-7 rounded-control border px-2.5 text-[12px] font-medium",
                                    days === d.days ? "border-primary bg-primary text-on-primary" : "border-line text-muted hover:text-ink")}>
                {t(d.labelKey)}
              </button>
            ))}
          </div>
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={!title.trim() || addM.isPending}>{t("common.save")}</Button>
            <Button type="button" variant="ghost" size="sm" onClick={() => { setAdding(false); setTitle(""); }}>{t("common.cancel")}</Button>
          </div>
        </form>
      )}
    </section>
  );
}
