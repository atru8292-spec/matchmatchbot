import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ChevronRight, Loader2, MessageCircle } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { fetchCalls, fetchEventGuests, fetchLeads, fetchTasks, leadActions } from "@/lib/api";
import { cn } from "@/lib/cn";
import { callWhen, clockTime, escalateLabel, isTelegramLead, socialUrl, waitedLabel, waitedTone } from "@/lib/format";
import type { CallItem, EventGuests, Lead } from "@/lib/types";
import { locale, useT, type Key } from "@/lib/i18n";
import type { TabId } from "@/components/nav";
import { TaskList } from "@/features/tasks/TasksScreen";
import { OutcomeDialog } from "@/features/calls/callUi";

const CDMX = "America/Mexico_City";
const day = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: CDMX });
const time = (iso: string) => clockTime(iso, CDMX);
const WAIT = { calm: "text-muted", warn: "text-ink", late: "text-danger" } as const;
const nameOf = (l: { name: string | null; whatsappName?: string | null }, fallback: string) => l.name || l.whatsappName || fallback;

// Ответ лида на утреннее напоминание о звонке (план Риты п.7): цвет только у того, что требует внимания
const CONFIRM: Record<string, { key: Key; cls: string }> = {
  confirmado: { key: "conf.confirmado", cls: "text-success" },
  pendiente: { key: "conf.pendiente", cls: "text-muted" },
  cambio: { key: "conf.cambio", cls: "text-danger" },
  cancelado: { key: "conf.cancelado", cls: "text-danger" },
};

// «Сегодня» по шагам из документа Риты (2026-11-27): слева список дел, сверху самое срочное, у каждой строки
// своя кнопка; справа созвоны дня с ответом на утреннее напоминание, кому бот отвечает сам, ближайший ивент.
// Раньше: четыре блока подряд, «Ждут ответа» смешивал лидов бота и лидов, которым нужен человек.
export function TodayScreen({ onOpenLead, onTab }: {
  onOpenLead: (phone: string) => void; onTab: (t: TabId) => void; userName?: string | null;
}) {
  const t = useT();
  const waiting = useQuery({ queryKey: ["leads", "today-waiting"], queryFn: () => fetchLeads({ view: "waiting", limit: 50 }), refetchInterval: 20_000 });
  // Instagram на одобрении — отдельным запросом: не теряется, даже если последнее сообщение не от лида или прошло 7 дней
  const red = useQuery({ queryKey: ["leads", "today-red"], queryFn: () => fetchLeads({ view: "red", limit: 50 }), refetchInterval: 20_000 });
  const calls = useQuery({ queryKey: ["calls"], queryFn: fetchCalls, refetchInterval: 30_000 });
  const today = useQuery({ queryKey: ["tasks", "today", "all"], queryFn: () => fetchTasks("today"), refetchInterval: 60_000 });
  const overdue = useQuery({ queryKey: ["tasks", "overdue", "all"], queryFn: () => fetchTasks("overdue"), refetchInterval: 60_000 });
  const event = useQuery({ queryKey: ["event", "guests"], queryFn: fetchEventGuests, refetchInterval: 60_000 });

  const todayKey = day(new Date().toISOString());
  const awaiting = calls.data?.awaitingOutcome ?? [];
  const awaitingPhones = new Set(awaiting.map((c) => c.phone));
  const callsToday = (calls.data?.upcoming ?? []).filter((c) => day(c.at) === todayKey && !awaitingPhones.has(c.phone));
  const tasks = [...(overdue.data ?? []), ...(today.data ?? [])];

  // кто ждет ответа и кто должен ответить: человек (бот передал, Instagram, ведет человек) или бот сам
  const leads = waiting.data?.leads ?? [];
  const handoff = leads.filter((l) => l.escalateReason && !l.redPendiente);
  const insta = [...(red.data?.leads ?? []), ...leads.filter((l) => l.redPendiente)]
    .filter((l, i, all) => l.redPendiente && all.findIndex((x) => x.phone === l.phone) === i);
  const reply = leads.filter((l) => !l.escalateReason && !l.redPendiente && l.mode === "manual");
  const bot = leads.filter((l) => !l.escalateReason && !l.redPendiente && l.mode !== "manual");

  const qs = [waiting, red, calls, today, overdue];
  const loaded = qs.every((q) => q.data && !q.isError);
  const todo = awaiting.length + handoff.length + insta.length + reply.length + tasks.length;

  return (
    <div className="px-4 py-4 lg:px-0">
      <p className="text-[13px] text-muted">
        {cap(new Date().toLocaleDateString(locale(), { weekday: "long", day: "numeric", month: "long", timeZone: CDMX }))}
      </p>
      <h1 className="font-display text-[24px] font-bold tracking-tight text-ink">{t("nav.today")}</h1>

      <div className="grid grid-cols-1 gap-x-8 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
        <div className="min-w-0">
          {loaded && todo === 0 && (
            <div className="mt-6 flex items-center gap-3 rounded-card border border-line bg-surface px-4 py-4">
              <CheckCircle2 size={20} className="shrink-0 text-success" />
              <span className="text-[15px] text-ink">{t("today.allDoneTitle")}</span>
            </div>
          )}

          {awaiting.length > 0 && (
            <Section title={t("today.secOutcome")} n={awaiting.length} onMore={() => onTab("calls")}>
              {awaiting.map((c) => <OutcomeRow key={c.phone + c.at} c={c} onOpen={() => onOpenLead(c.phone)} />)}
            </Section>
          )}

          {handoff.length > 0 && (
            <Section title={t("today.secHandoff")} n={handoff.length}>
              {handoff.map((l) => (
                <Row key={l.phone} onOpen={() => onOpenLead(l.phone)} name={nameOf(l, t("common.noName"))}
                     line={<span className="font-medium text-danger">{escalateLabel(l.escalateReason)}</span>}
                     sub={l.lastMessagePreview} wait={l.waitingSince}
                     action={!isTelegramLead(l.phone) && (
                       <a href={`https://wa.me/${l.phone.replace(/\D/g, "")}`} target="_blank" rel="noreferrer"
                          className="inline-flex h-8 items-center gap-1.5 rounded-control border border-line bg-surface px-3 text-[13px] font-medium text-ink hover:border-ink/25">
                         <MessageCircle size={14} /> {t("today.write")}
                       </a>
                     )} />
              ))}
            </Section>
          )}

          {insta.length > 0 && (
            <Section title={t("today.secInsta")} n={insta.length}>
              {insta.map((l) => <InstaRow key={l.phone} l={l} onOpen={() => onOpenLead(l.phone)} />)}
            </Section>
          )}

          {reply.length > 0 && (
            <Section title={t("today.secReply")} n={reply.length} onMore={() => onTab("leads")}>
              {reply.map((l) => (
                <Row key={l.phone} onOpen={() => onOpenLead(l.phone)} name={nameOf(l, t("common.noName"))}
                     sub={l.lastMessagePreview} wait={l.waitingSince} />
              ))}
            </Section>
          )}

          {tasks.length > 0 && (
            <section className="mt-6">
              <Title title={t("today.secTasks")} n={tasks.length} onMore={() => onTab("tasks")} />
              <TaskList tasks={tasks} onOpenLead={onOpenLead} />
            </section>
          )}
        </div>

        <div className="min-w-0">
          <Section title={t("today.callsTodayTitle")} n={callsToday.length || undefined} onMore={() => onTab("calls")}>
            {callsToday.length === 0 ? (
              <li className="px-4 py-3 text-[14px] text-muted">{calls.data ? t("today.callsNone") : t("common.loading")}</li>
            ) : callsToday.map((c) => {
              const conf = c.confirm ? CONFIRM[c.confirm] : undefined;
              return (
                <li key={c.phone + c.at}>
                  <button onClick={() => onOpenLead(c.phone)} className="flex w-full items-center gap-4 px-4 py-2.5 text-left hover:bg-elevated">
                    <span className="w-12 shrink-0 font-display text-[16px] font-semibold text-ink tabnums">{time(c.at)}</span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15px] font-medium text-ink">{c.name || t("common.noName")}</span>
                      <span className="block truncate text-[13px] text-muted">
                        {c.assignee ? t("common.handledBy", { name: c.assignee }) : ""}
                        {conf && <>{c.assignee ? ", " : ""}<span className={cn("font-medium", conf.cls)}>{t(conf.key)}</span></>}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </Section>

          {bot.length > 0 && (
            <Section title={t("today.botHandles")} n={bot.length} onMore={() => onTab("leads")} hint={t("today.botHint")}>
              {bot.slice(0, 5).map((l) => (
                <Row key={l.phone} onOpen={() => onOpenLead(l.phone)} name={nameOf(l, t("common.noName"))}
                     sub={l.lastMessagePreview} wait={l.waitingSince} quiet />
              ))}
            </Section>
          )}

          {event.data?.event.date && <EventBlock data={event.data} onOpen={() => onTab("event")} />}
        </div>
      </div>
    </div>
  );
}

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

function Title({ title, n, onMore, hint }: { title: string; n?: number; onMore?: () => void; hint?: string }) {
  const t = useT();
  return (
    <div className="pb-2">
      <div className="flex items-center justify-between">
        <h2 className="text-[14px] font-semibold text-ink">
          {title}{n != null && <span className="ml-1.5 font-semibold text-muted tabnums">{n}</span>}
        </h2>
        {onMore && <button onClick={onMore} className="inline-flex items-center text-[13px] text-muted hover:text-ink">{t("common.allLc")} <ChevronRight size={14} /></button>}
      </div>
      {hint && <p className="text-[12px] text-muted">{hint}</p>}
    </div>
  );
}

function Section({ title, n, onMore, hint, children }: { title: string; n?: number; onMore?: () => void; hint?: string; children: React.ReactNode }) {
  return (
    <section className="mt-6">
      <Title title={title} n={n} onMore={onMore} hint={hint} />
      <ul className="divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">{children}</ul>
    </section>
  );
}

// Строка дела: слева кто и что (нажать — открыть лида), справа сколько ждет и кнопка действия
function Row({ name, line, sub, wait, action, onOpen, quiet }: {
  name: string; line?: React.ReactNode; sub?: string | null; wait?: string | null; action?: React.ReactNode;
  onOpen: () => void; quiet?: boolean;
}) {
  return (
    // кнопки справа; если места мало (телефон), переносятся под текст
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5 hover:bg-elevated/60">
      <button onClick={onOpen} className="min-w-0 flex-1 basis-[12rem] text-left">
        <span className="flex items-baseline gap-2">
          <span className={cn("truncate text-[15px] font-medium", quiet ? "text-ink/80" : "text-ink")}>{name}</span>
          {wait && <span className={cn("shrink-0 text-[12px] tabnums", quiet ? "text-muted" : WAIT[waitedTone(wait)])}>{waitedLabel(wait)}</span>}
        </span>
        {line && <span className="line-clamp-2 block text-[13px]">{line}</span>}
        {sub && <span className="block truncate text-[13px] text-muted">{sub}</span>}
      </button>
      {action && <div className="ml-auto flex shrink-0 items-center gap-2">{action}</div>}
    </li>
  );
}

// После созвона: отметить итог прямо отсюда (окно итога, как в карточке)
function OutcomeRow({ c, onOpen }: { c: CallItem; onOpen: () => void }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Row name={c.name || t("common.noName")} onOpen={onOpen}
           line={<span className="text-muted">{t("today.callWas", { when: callWhen(c.at) })}{c.assignee ? `, ${c.assignee}` : ""}</span>}
           action={<Button size="sm" onClick={() => setOpen(true)}>{t("today.markBtn")}</Button>} />
      <OutcomeDialog phone={c.phone} callId={c.callId ?? null} open={open} onOpenChange={setOpen} callAssignee={c.assignee} />
    </>
  );
}

// Вместо фото Instagram: одобрить или попросить фото прямо из списка (как кнопки в Telegram)
function InstaRow({ l, onOpen }: { l: Lead; onOpen: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const url = socialUrl(l.redPendiente);
  const m = useMutation({
    mutationFn: (accion: "ok" | "foto") => leadActions.redSocial(l.phone, accion),
    onSettled: () => { qc.invalidateQueries({ queryKey: ["leads"] }); qc.invalidateQueries({ queryKey: ["lead", l.phone] }); },
  });
  return (
    <Row name={nameOf(l, t("common.noName"))} onOpen={onOpen} wait={l.waitingSince}
         line={<span className="text-ink">{t("today.instaSent", { red: l.redPendiente ?? "" })}
           {url && <> <a href={url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}
                         className="font-medium text-primary underline underline-offset-2">{t("card.redProfile")}</a></>}</span>}
         action={<>
           <Button size="sm" variant="secondary" disabled={m.isPending} onClick={() => m.mutate("foto")}>{t("card.redFoto")}</Button>
           <Button size="sm" disabled={m.isPending} onClick={() => m.mutate("ok")}>
             {m.isPending ? <Loader2 size={15} className="animate-spin" /> : t("card.redOk")}
           </Button>
         </>} />
  );
}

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
          <span className="block truncate text-[15px] font-medium text-ink">{cap(d.toLocaleDateString(locale(), { weekday: "long", timeZone: CDMX }))}{ev.address ? `, ${ev.address}` : ""}</span>
          <span className="mt-0.5 block text-[13px] text-muted">
            {ev.capacity ? t("today.eventSeats", { n: data.taken, cap: ev.capacity }) : t("today.eventGoing", { n: data.taken })}
            {data.counts.maybe ? `, ${t("today.eventMaybe", { n: data.counts.maybe })}` : ""}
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
      <h2 className={cn("text-[14px] font-semibold", danger ? "text-danger" : "text-ink")}>{title}</h2>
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

