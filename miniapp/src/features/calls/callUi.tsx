import { useEffect, useRef, useState, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileAudio, Loader2, Sparkles, Upload, X, FileText } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { fetchBrief, fetchCallItem, fetchLeadDetail, leadActions, setCallOutcome, uploadCallRecording } from "@/lib/api";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { callWhen, dueInDaysCdmx, formatClock, profileLine, senderPrefix } from "@/lib/format";
import { tr, useT, type Key } from "@/lib/i18n";
import { stageName } from "@/lib/stages";
import type { CallOutcome, CallSummary, LeadDetail } from "@/lib/types";
import { HANDLERS } from "@/lib/team";
import { isRejectedPhoto } from "@/lib/photoVerdict";

// Итоги созвона в порядке показа → ключ подписи (словарь i18n).
const OUTCOME_KEY: Record<CallOutcome, Key> = {
  bought: "outcome.bought",
  not_bought: "outcome.not_bought",
  thinking: "outcome.thinking",
  no_show: "outcome.no_show",
  rescheduled: "outcome.rescheduled",
};
export const OUTCOMES = Object.keys(OUTCOME_KEY) as CallOutcome[];

/** Подпись итога на текущем языке (незнакомый код с сервера — как есть). */
export function outcomeLabel(o: CallOutcome): string {
  const key = OUTCOME_KEY[o];
  return key ? tr(key) : o;
}

export const OUTCOME_TONE: Record<CallOutcome, string> = {
  bought: "bg-success-bg text-success",
  not_bought: "bg-neutral-bg text-neutral",
  thinking: "bg-accent-bg text-accent-ink",
  no_show: "bg-danger-bg text-danger",
  rescheduled: "bg-info-bg text-info",
};

// Обновить всё, что показывает созвоны и лида
function useRefreshCalls(phone: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["lead", phone] });
    qc.invalidateQueries({ queryKey: ["calls"] });
    qc.invalidateQueries({ queryKey: ["leads"] });
  };
}

function Modal({ open, onOpenChange, title, children, wide }: {
  open: boolean; onOpenChange: (o: boolean) => void; title: string; children: ReactNode; wide?: boolean;
}) {
  const t = useT();
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <Dialog.Content className={cn(
          "fixed inset-x-0 bottom-0 z-50 max-h-[90vh] overflow-y-auto rounded-t-card border border-line bg-surface p-5 shadow-lift focus:outline-none",
          "sm:inset-auto sm:left-1/2 sm:top-1/2 sm:bottom-auto sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-card",
          wide ? "sm:w-[min(92vw,40rem)]" : "sm:w-[min(92vw,26rem)]",
        )}>
          <div className="mb-4 flex items-start justify-between gap-4">
            <Dialog.Title className="font-display text-lg font-semibold text-ink">{title}</Dialog.Title>
            <Dialog.Close aria-label={t("common.close")} className="grid h-8 w-8 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink">
              <X size={18} />
            </Dialog.Close>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** «10,000» / «$10 000» → 10000; мусор или 0 — не передаём. */
export function parseAmount(v: string): number | undefined {
  const n = Number(v.replace(/[\s,$]/g, ""));
  return Number.isFinite(n) && n > 0 ? n : undefined;
}

// «Купил» → предложить перенести в клиенты: по правилам бот клиентам агентства не пишет (они у Ани лично),
// но список клиентов меняем только руками — поэтому вопрос, а не автоматом (2026-11-27).
export function ClientPrompt({ phone, open, onClose }: { phone: string; open: boolean; onClose: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => leadActions.addWhitelist(phone),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["lead", phone] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["pipeline"] });
      onClose();
    },
  });
  return (
    <ConfirmDialog open={open} onOpenChange={(o) => !o && onClose()} title={t("client.promptTitle")}
                   description={t("client.promptBody")} confirmLabel={t("client.promptYes")}
                   pending={m.isPending} onConfirm={() => m.mutate()} />
  );
}

/** Лид уже в клиентах? (по кэшу карточки; неизвестно — считаем, что нет) */
function isClientCached(qc: ReturnType<typeof useQueryClient>, phone: string): boolean {
  return Boolean(qc.getQueryData<{ isClient?: boolean }>(["lead", phone])?.isClient);
}

// ===== Итог созвона =====
// «Что дальше» по итогу (шаг 7, 2026-11-27): задача по умолчанию и через сколько дней.
// «Не купил» → предложить ивент (лестница сервис → ивент → курсы). Купил — задача выключена.
const NEXT: Record<CallOutcome, { key: Key; days: number; on: boolean }> = {
  thinking: { key: "next.thinking", days: 2, on: true },   // Рита 2026-12-02: фоллоу ап через 2 дня
  no_show: { key: "next.no_show", days: 1, on: true },
  rescheduled: { key: "next.rescheduled", days: 1, on: true },
  not_bought: { key: "next.not_bought", days: 7, on: true },
  bought: { key: "next.bought", days: 1, on: false },
};
const DAYS = [1, 2, 3, 7] as const;
const REASONS: Key[] = ["why.expensive", "why.notNow", "why.far", "why.other"];

const dueIn = dueInDaysCdmx;

export function OutcomeDialog({ phone, callId, open, onOpenChange, preset, followUp, onTask, callAssignee }: {
  phone: string; callId?: number | null; open: boolean; onOpenChange: (o: boolean) => void;
  preset?: CallOutcome | null;    // уже выбранный итог (из разбора «Похоже: думает» → «Отметить»)
  followUp?: { text: string; inDays: number } | null;   // задача из разбора записи — подставляем её
  onTask?: () => void;            // задача создана (разбор прячет свою кнопку «Создать»)
  callAssignee?: string | null;   // кто вёл созвон (из списка созвонов, когда карточки лида нет в кэше)
}) {
  const t = useT();
  const qc = useQueryClient();
  const refresh = useRefreshCalls(phone);
  const lead = qc.getQueryData<LeadDetail>(["lead", phone]);
  const [askClient, setAskClient] = useState(false);
  const [outcome, setOutcome] = useState<CallOutcome | null>(preset ?? null);
  const [reason, setReason] = useState("");
  const [amount, setAmount] = useState("");
  const [taskOn, setTaskOn] = useState(false);
  const [taskTitle, setTaskTitle] = useState("");
  const [taskDays, setTaskDays] = useState<number>(3);
  const [assignee, setAssignee] = useState<string | null>(null);
  // что купил: подбор или ивент (сделка в своей воронке); по умолчанию — по интересу лида
  const [product, setProduct] = useState<"agency" | "event">(lead?.interest === "event" ? "event" : "agency");
  // выбрали итог → подставить задачу по умолчанию (из разбора записи — если есть)
  const pick = (o: CallOutcome | null) => {
    setOutcome(o);
    if (!o) return;
    const n = NEXT[o];
    const fromCall = followUp && o !== "bought" ? followUp : null;
    setTaskOn(n.on);
    setTaskTitle(fromCall ? fromCall.text : t(n.key));
    setTaskDays(fromCall ? fromCall.inDays : n.days);
  };
  useEffect(() => {
    if (!open) return;
    pick(preset ?? null);
    const team = HANDLERS as readonly string[];
    const who = [callAssignee, lead?.videocallAssignee, lead?.owner].find((x) => x && team.includes(x)) ?? null;
    setAssignee(who);
    setProduct(lead?.interest === "event" ? "event" : "agency");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, preset]);
  const m = useMutation({
    mutationFn: () => setCallOutcome(phone, {
      outcome: outcome!, callId,
      reason: reason.trim() || undefined,
      amount: parseAmount(amount),
      task: taskOn && taskTitle.trim() ? { title: taskTitle.trim(), dueAt: dueIn(taskDays), assignee } : null,
      product,
    }),
    onSuccess: () => {
      refresh();
      if (taskOn && taskTitle.trim()) { qc.invalidateQueries({ queryKey: ["tasks"] }); onTask?.(); }
      const ask = outcome === "bought" && !isClientCached(qc, phone);
      setOutcome(null); setReason(""); setAmount("");
      if (ask) setAskClient(true);          // окно закроем после ответа про клиентов
      else onOpenChange(false);
    },
  });
  if (askClient) {
    return <ClientPrompt phone={phone} open onClose={() => { setAskClient(false); onOpenChange(false); }} />;
  }
  return (
    <Modal open={open} onOpenChange={onOpenChange} title={t("outcome.title")}>
      <div className="grid grid-cols-2 gap-2">
        {OUTCOMES.map((o) => (
          <button key={o} onClick={() => pick(o)} aria-pressed={outcome === o}
                  className={cn("h-11 rounded-control border text-[15px] font-medium transition-colors duration-150 ease-standard",
                                o === "bought" && "col-span-2",
                                outcome === o ? "border-primary bg-primary text-on-primary" : "border-line bg-surface text-ink hover:bg-elevated")}>
            {outcomeLabel(o)}
          </button>
        ))}
      </div>
      {outcome === "bought" && (
        <div className="mt-4 flex gap-1.5" role="group" aria-label={t("deal.title")}>
          {(["agency", "event"] as const).map((p) => (
            <button key={p} type="button" aria-pressed={product === p} onClick={() => setProduct(p)}
                    className={cn("h-8 rounded-control border px-3 text-[13px] font-medium", product === p ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
              {t(p === "agency" ? "deal.p.agency" : "deal.p.event")}
            </button>
          ))}
        </div>
      )}
      {outcome === "bought" && (
        <label className="mt-4 block">
          <span className="mb-1 block text-sm text-muted">{t(product === "event" ? "common.amountOptMxn" : "common.amountOpt")}</span>
          <input value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal"
                 className="h-11 w-full rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" />
        </label>
      )}
      {outcome && outcome !== "bought" && (
        <label className="mt-4 block">
          <span className="mb-1 block text-sm text-muted">{outcome === "not_bought" ? t("common.whyOpt") : t("outcome.commentOpt")}</span>
          <input value={reason} onChange={(e) => setReason(e.target.value)}
                 placeholder={outcome === "not_bought" ? t("common.whyPh") : ""}
                 className="h-11 w-full rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" />
        </label>
      )}
      {outcome === "not_bought" && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {REASONS.map((k) => (
            <button key={k} type="button" onClick={() => setReason(t(k))} aria-pressed={reason === t(k)}
                    className={cn("h-7 rounded-control border px-2.5 text-[13px]", reason === t(k) ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
              {t(k)}
            </button>
          ))}
        </div>
      )}

      {/* что дальше: задача сразу с итогом */}
      {outcome && (
        <section className="mt-5 rounded-control border border-line bg-paper p-3">
          <label className="flex items-center gap-2 text-[14px] font-medium text-ink">
            <input type="checkbox" checked={taskOn} onChange={(e) => setTaskOn(e.target.checked)} className="h-4 w-4 accent-[oklch(var(--color-primary))]" />
            {t("next.title")}
          </label>
          {taskOn && (
            <div className="mt-2.5 space-y-2.5">
              <input value={taskTitle} onChange={(e) => setTaskTitle(e.target.value)} aria-label={t("next.task")}
                     className="h-10 w-full rounded-control border border-line bg-surface px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" />
              <div className="flex flex-wrap items-center gap-1.5">
                {Array.from(new Set([...DAYS, taskDays])).sort((a, b) => a - b).map((d) => (
                  <button key={d} type="button" onClick={() => setTaskDays(d)} aria-pressed={taskDays === d}
                          className={cn("h-7 rounded-control border px-2.5 text-[13px]", taskDays === d ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
                    {d === 1 ? t("time.tomorrow") : t("next.inDays", { n: d })}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-[13px] text-muted">{t("next.who")}</span>
                {HANDLERS.map((n) => (
                  <button key={n} type="button" onClick={() => setAssignee(assignee === n ? null : n)} aria-pressed={assignee === n}
                          className={cn("h-7 rounded-control border px-2.5 text-[13px]", assignee === n ? "border-primary bg-primary/10 text-primary" : "border-line text-muted hover:text-ink")}>
                    {n}
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>
      )}
      {m.isError && <p role="alert" className="mt-3 text-sm text-danger">{t("outcome.saveFailed")}</p>}
      <div className="mt-5 flex justify-end gap-2">
        <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>{t("common.cancel")}</Button>
        <Button size="sm" disabled={!outcome || m.isPending} onClick={() => m.mutate()}>
          {m.isPending ? <Loader2 size={16} className="animate-spin" /> : t("common.save")}
        </Button>
      </div>
    </Modal>
  );
}

// ===== Загрузка записи =====
const ACCEPT = "audio/*,video/*,.m4a,.mp3,.ogg,.opus,.wav,.aac,.webm,.mp4,.mov";

export function UploadRecording({ phone, callAt, size = "sm", variant = "secondary", label }: {
  phone: string; callAt?: string | null; size?: "sm" | "md"; variant?: "primary" | "secondary"; label?: string;
}) {
  const t = useT();
  const refresh = useRefreshCalls(phone);
  const input = useRef<HTMLInputElement>(null);
  const [pct, setPct] = useState<number | null>(null);
  const [callId, setCallId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  // после загрузки ждём разбор: опрос раз в 5 секунд, пока идёт
  const item = useQuery({
    queryKey: ["call", callId],
    queryFn: () => fetchCallItem(callId!),
    enabled: callId !== null,
    // опрос, пока идёт разбор; ошибка запроса — стоп (иначе «Расшифровываю…» навсегда)
    refetchInterval: (q) => (q.state.status === "error" ? false
      : q.state.data?.status === "processing" || !q.state.data ? 5000 : false),
  });
  const status = item.data?.status;
  useEffect(() => {
    if (status === "done" || status === "failed") refresh();
  }, [status]); // eslint-disable-line react-hooks/exhaustive-deps

  const onFile = async (f: File | undefined) => {
    if (!f) return;
    setError(null);
    setPct(0);
    try {
      const rec = await uploadCallRecording(phone, f, setPct, callAt ?? undefined);
      setCallId(rec.id);
      refresh();
    } catch (e: any) {
      setError(e?.message || t("upload.failed"));
    } finally {
      setPct(null);
      if (input.current) input.current.value = "";
    }
  };

  let state: ReactNode = null;
  if (pct !== null) state = <span className="text-[13px] text-muted tabnums">{t("upload.progress", { n: pct })}</span>;
  else if (callId !== null && item.isError) state = <span className="text-[13px] text-danger">{t("upload.statusFailed")}</span>;
  else if (callId !== null && (!status || status === "processing"))
    state = <span className="inline-flex items-center gap-1.5 text-[13px] text-muted"><Loader2 size={14} className="animate-spin" /> {t("upload.transcribing")}</span>;
  else if (status === "done") state = <span className="text-[13px] text-success">{t("upload.ready")}</span>;
  else if (status === "failed") state = <span className="text-[13px] text-danger">{t("upload.notProcessed", { err: item.data?.error || t("upload.errorFallback") })}</span>;
  else if (error) state = <span className="text-[13px] text-danger">{error}</span>;

  return (
    <div className="flex flex-wrap items-center gap-3">
      <input ref={input} type="file" accept={ACCEPT} className="hidden" onChange={(e) => onFile(e.target.files?.[0])} />
      <Button variant={variant} size={size} icon={<Upload size={16} />} disabled={pct !== null}
              onClick={() => input.current?.click()} data-tour="upload-rec">
        {label ?? t("upload.label")}
      </Button>
      {state}
    </div>
  );
}

// ===== Подготовка к созвону =====
export function PrepDialog({ phone, open, onOpenChange }: { phone: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const t = useT();
  const detail = useQuery({ queryKey: ["lead", phone], queryFn: () => fetchLeadDetail(phone), enabled: open });
  const brief = useMutation({ mutationFn: () => fetchBrief(phone) });
  const d = detail.data;
  return (
    <Modal open={open} onOpenChange={onOpenChange} title={d ? t("prep.title", { name: d.name || d.whatsappName || t("common.leadLc") }) : t("common.prep")} wide>
      {!d ? (
        <Loader2 size={20} className="animate-spin text-muted" />
      ) : (
        <div className="space-y-5">
          <PrepFacts d={d} />
          <section>
            <div className="mb-2 flex items-center justify-between gap-3">
              <h3 className="text-[14px] font-semibold text-ink">{t("prep.brief")}</h3>
              <Button variant="secondary" size="sm" icon={brief.isPending ? <Loader2 size={15} className="animate-spin" /> : <Sparkles size={15} />}
                      disabled={brief.isPending} onClick={() => brief.mutate()}>
                {brief.data ? t("prep.refresh") : t("prep.make")}
              </Button>
            </div>
            {brief.data ? (
              <div className="whitespace-pre-wrap rounded-control bg-elevated px-3 py-2.5 text-[14px] leading-relaxed text-ink">{brief.data}</div>
            ) : brief.isError ? (
              <p className="text-sm text-danger">{t("prep.failed")}</p>
            ) : null}
          </section>
          <PrepNotes d={d} />
          <PrepLastMessages d={d} />
        </div>
      )}
    </Modal>
  );
}

function PrepFacts({ d }: { d: LeadDetail }) {
  const t = useT();
  // фото, которые бот не принял (дети, женщина, размыто), не выдаем за фото лида
  const good = d.photos.filter((p) => !isRejectedPhoto(p.verdict));
  const photo = good.find((p) => p.verdict === "ok") ?? good[0];
  const facts = [profileLine(d), d.maritalStatus].filter(Boolean).join(", ");
  const call = d.videocallAt ? callWhen(d.videocallAt) : null;
  return (
    <div className="flex gap-4">
      {photo && <img src={photo.url} alt="" className="h-24 w-24 shrink-0 rounded-card object-cover" />}
      <div className="min-w-0 space-y-1 text-[14px]">
        {facts && <p className="font-medium text-ink">{facts}</p>}
        <p className="text-muted">{stageName(d.funnelStage, d.funnelStageLabel)}{d.interest ? `, ${t(d.interest === "event" ? "interestLc.event" : d.interest === "both" ? "interestLc.both" : "interestLc.agency")}` : ""}</p>
        {call && <p className="text-muted">{t("prep.call", { when: call })}{d.videocallAssignee ? t("prep.handledBy", { name: d.videocallAssignee }) : ""}</p>}
        {good.length > 1 && <p className="text-muted">{t("prep.photosN", { n: good.length })}</p>}
      </div>
    </div>
  );
}

function PrepNotes({ d }: { d: LeadDetail }) {
  const t = useT();
  const notes = d.timeline.filter((i) => i.kind === "note").slice(-3);
  if (!notes.length) return null;
  return (
    <section>
      <h3 className="mb-2 text-[14px] font-semibold text-ink">{t("prep.notes")}</h3>
      <ul className="space-y-1.5">
        {notes.map((n) => n.kind === "note" && (
          <li key={n.id} className="rounded-control bg-accent-bg/60 px-3 py-2 text-[14px] text-ink">{n.text}</li>
        ))}
      </ul>
    </section>
  );
}

function PrepLastMessages({ d }: { d: LeadDetail }) {
  const t = useT();
  const msgs = d.timeline.filter((i) => i.kind === "message").slice(-6);
  if (!msgs.length) return null;
  return (
    <section>
      <h3 className="mb-2 text-[14px] font-semibold text-ink">{t("prep.lastMessages")}</h3>
      <ul className="space-y-1">
        {msgs.map((m) => m.kind === "message" && (
          <li key={m.id} className="text-[14px] leading-snug">
            <span className="text-muted tabnums">{formatClock(m.createdAt)} </span>
            <span className={m.direction === "inbound" ? "text-ink" : "text-muted"}>
              {senderPrefix(m.direction, m.sender, m.author)}{m.text}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

// ===== Разбор созвона (в ленте и на экране созвонов) =====
export function CallSummaryView({ s }: { s: CallSummary }) {
  const t = useT();
  const list = (title: string, items: string[]) =>
    items.length ? (
      <div>
        <p className="text-[13px] font-semibold text-muted">{title}</p>
        <ul className="mt-0.5 list-disc space-y-0.5 pl-5 text-[14px] text-ink">{items.map((x, i) => <li key={i}>{x}</li>)}</ul>
      </div>
    ) : null;
  const line = (title: string, text: string | undefined) =>
    text ? <div><p className="text-[13px] font-semibold text-muted">{title}</p><p className="text-[14px] text-ink">{text}</p></div> : null;
  return (
    <div className="space-y-2.5">
      <p className="text-[14px] leading-relaxed text-ink">{s.brief}</p>
      {line(t("sum.goal"), s.goal)}
      {list(t("sum.aboutHim"), s.aboutHim ?? [])}
      {list(t("sum.lookingFor"), s.lookingFor ?? [])}
      {list(t("sum.important"), s.important)}
      {list(t("sum.questions"), s.questions ?? [])}
      {line(t("sum.price"), s.priceTalk)}
      {list(t("sum.objections"), s.objections)}
      {list(t("sum.agreements"), s.agreements)}
      {list(t("sum.promises"), s.promises ?? [])}
      {(s.warnings ?? []).length > 0 && (
        <div className="rounded-control bg-danger-bg px-3 py-2">
          <p className="text-[13px] font-semibold text-danger">{t("sum.warnings")}</p>
          <ul className="mt-0.5 list-disc space-y-0.5 pl-5 text-[14px] text-ink">{s.warnings!.map((x, i) => <li key={i}>{x}</li>)}</ul>
        </div>
      )}
      {line(t("sum.next"), s.nextStep)}
    </div>
  );
}

export function TranscriptButton({ callId, link }: { callId: number; link?: boolean }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const q = useQuery({ queryKey: ["call", callId, "full"], queryFn: () => fetchCallItem(callId), enabled: open });
  return (
    <>
      {link ? (
        <Button variant="secondary" size="sm" icon={<FileText size={15} />} onClick={() => setOpen(true)}>{t("call.transcriptLink")}</Button>
      ) : (
        <Button variant="ghost" size="sm" icon={<FileAudio size={15} />} onClick={() => setOpen(true)}>{t("transcript.button")}</Button>
      )}
      <Modal open={open} onOpenChange={setOpen} title={t("transcript.title")} wide>
        {q.isPending ? <Loader2 size={20} className="animate-spin text-muted" /> : (
          <div className="whitespace-pre-wrap text-[14px] leading-relaxed text-ink">{q.data?.transcript || t("transcript.empty")}</div>
        )}
      </Modal>
    </>
  );
}
