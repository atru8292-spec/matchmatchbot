import { useEffect, useRef, useState, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileAudio, Loader2, Sparkles, Upload, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { fetchBrief, fetchCallItem, fetchLeadDetail, setCallOutcome, uploadCallRecording } from "@/lib/api";
import { callWhen, formatClock, profileLine } from "@/lib/format";
import type { CallOutcome, CallSummary, LeadDetail } from "@/lib/types";

export const OUTCOME_LABEL: Record<CallOutcome, string> = {
  bought: "Купил",
  not_bought: "Не купил",
  thinking: "Думает",
  no_show: "Не пришёл",
  rescheduled: "Перенёс",
};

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
            <Dialog.Close aria-label="Закрыть" className="grid h-8 w-8 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink">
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

// ===== Итог созвона =====
export function OutcomeDialog({ phone, callId, open, onOpenChange }: {
  phone: string; callId?: number | null; open: boolean; onOpenChange: (o: boolean) => void;
}) {
  const refresh = useRefreshCalls(phone);
  const [outcome, setOutcome] = useState<CallOutcome | null>(null);
  const [reason, setReason] = useState("");
  const [amount, setAmount] = useState("");
  const m = useMutation({
    mutationFn: () => setCallOutcome(phone, {
      outcome: outcome!, callId,
      reason: reason.trim() || undefined,
      amount: parseAmount(amount),
    }),
    onSuccess: () => { refresh(); onOpenChange(false); setOutcome(null); setReason(""); setAmount(""); },
  });
  return (
    <Modal open={open} onOpenChange={onOpenChange} title="Итог созвона">
      <div className="grid grid-cols-2 gap-2">
        {(Object.keys(OUTCOME_LABEL) as CallOutcome[]).map((o) => (
          <button key={o} onClick={() => setOutcome(o)} aria-pressed={outcome === o}
                  className={cn("h-11 rounded-control border text-[15px] font-medium transition-colors duration-150 ease-standard",
                                o === "bought" && "col-span-2",
                                outcome === o ? "border-primary bg-primary text-on-primary" : "border-line bg-surface text-ink hover:bg-elevated")}>
            {OUTCOME_LABEL[o]}
          </button>
        ))}
      </div>
      {outcome === "bought" && (
        <label className="mt-4 block">
          <span className="mb-1 block text-sm text-muted">Сумма, USD (можно пусто)</span>
          <input value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal"
                 className="h-11 w-full rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" />
        </label>
      )}
      {outcome && outcome !== "bought" && (
        <label className="mt-4 block">
          <span className="mb-1 block text-sm text-muted">{outcome === "not_bought" ? "Почему" : "Комментарий"} (можно пусто)</span>
          <input value={reason} onChange={(e) => setReason(e.target.value)}
                 placeholder={outcome === "not_bought" ? "дорого, не сейчас, пропал…" : ""}
                 className="h-11 w-full rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" />
        </label>
      )}
      {m.isError && <p role="alert" className="mt-3 text-sm text-danger">Не сохранилось, попробуй ещё раз</p>}
      <div className="mt-5 flex justify-end gap-2">
        <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>Отмена</Button>
        <Button size="sm" disabled={!outcome || m.isPending} onClick={() => m.mutate()}>
          {m.isPending ? <Loader2 size={16} className="animate-spin" /> : "Сохранить"}
        </Button>
      </div>
    </Modal>
  );
}

// ===== Загрузка записи =====
const ACCEPT = "audio/*,video/*,.m4a,.mp3,.ogg,.opus,.wav,.aac,.webm,.mp4,.mov";

export function UploadRecording({ phone, callAt, size = "sm", variant = "secondary", label = "Загрузить запись" }: {
  phone: string; callAt?: string | null; size?: "sm" | "md"; variant?: "primary" | "secondary"; label?: string;
}) {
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
      setError(e?.message || "Не загрузилось");
    } finally {
      setPct(null);
      if (input.current) input.current.value = "";
    }
  };

  let state: ReactNode = null;
  if (pct !== null) state = <span className="text-[13px] text-muted tabnums">Загрузка {pct}%</span>;
  else if (callId !== null && item.isError) state = <span className="text-[13px] text-danger">Не удалось узнать статус, обнови страницу</span>;
  else if (callId !== null && (!status || status === "processing"))
    state = <span className="inline-flex items-center gap-1.5 text-[13px] text-muted"><Loader2 size={14} className="animate-spin" /> Расшифровываю, 1–3 минуты</span>;
  else if (status === "done") state = <span className="text-[13px] text-success">Разбор готов</span>;
  else if (status === "failed") state = <span className="text-[13px] text-danger">Не разобралось: {item.data?.error || "ошибка"}</span>;
  else if (error) state = <span className="text-[13px] text-danger">{error}</span>;

  return (
    <div className="flex flex-wrap items-center gap-3">
      <input ref={input} type="file" accept={ACCEPT} className="hidden" onChange={(e) => onFile(e.target.files?.[0])} />
      <Button variant={variant} size={size} icon={<Upload size={16} />} disabled={pct !== null}
              onClick={() => input.current?.click()}>
        {label}
      </Button>
      {state}
    </div>
  );
}

// ===== Подготовка к созвону =====
export function PrepDialog({ phone, open, onOpenChange }: { phone: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const detail = useQuery({ queryKey: ["lead", phone], queryFn: () => fetchLeadDetail(phone), enabled: open });
  const brief = useMutation({ mutationFn: () => fetchBrief(phone) });
  const d = detail.data;
  return (
    <Modal open={open} onOpenChange={onOpenChange} title={d ? `Подготовка: ${d.name || d.whatsappName || "лид"}` : "Подготовка"} wide>
      {!d ? (
        <Loader2 size={20} className="animate-spin text-muted" />
      ) : (
        <div className="space-y-5">
          <PrepFacts d={d} />
          <section>
            <div className="mb-2 flex items-center justify-between gap-3">
              <h3 className="text-[14px] font-semibold text-ink">Выжимка переписки</h3>
              <Button variant="secondary" size="sm" icon={brief.isPending ? <Loader2 size={15} className="animate-spin" /> : <Sparkles size={15} />}
                      disabled={brief.isPending} onClick={() => brief.mutate()}>
                {brief.data ? "Обновить" : "Сделать"}
              </Button>
            </div>
            {brief.data ? (
              <div className="whitespace-pre-wrap rounded-control bg-elevated px-3 py-2.5 text-[14px] leading-relaxed text-ink">{brief.data}</div>
            ) : brief.isError ? (
              <p className="text-sm text-danger">Не получилось, попробуй ещё раз</p>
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
  const photo = d.photos.find((p) => p.verdict === "ok") ?? d.photos[0];
  const facts = [profileLine(d), d.maritalStatus].filter(Boolean).join(" · ");
  const call = d.videocallAt ? callWhen(d.videocallAt) : null;
  return (
    <div className="flex gap-4">
      {photo && <img src={photo.url} alt="" className="h-24 w-24 shrink-0 rounded-card object-cover" />}
      <div className="min-w-0 space-y-1 text-[14px]">
        {facts && <p className="font-medium text-ink">{facts}</p>}
        <p className="text-muted">{d.funnelStageLabel}{d.interest ? ` · ${d.interest === "event" ? "ивент" : d.interest === "both" ? "ивент и подбор" : "подбор"}` : ""}</p>
        {call && <p className="text-muted">Созвон {call}{d.videocallAssignee ? ` · ведёт ${d.videocallAssignee}` : ""}</p>}
        {d.photos.length > 1 && <p className="text-muted">Фото: {d.photos.length}</p>}
      </div>
    </div>
  );
}

function PrepNotes({ d }: { d: LeadDetail }) {
  const notes = d.timeline.filter((i) => i.kind === "note").slice(-3);
  if (!notes.length) return null;
  return (
    <section>
      <h3 className="mb-2 text-[14px] font-semibold text-ink">Заметки</h3>
      <ul className="space-y-1.5">
        {notes.map((n) => n.kind === "note" && (
          <li key={n.id} className="rounded-control bg-accent-bg/60 px-3 py-2 text-[14px] text-ink">{n.text}</li>
        ))}
      </ul>
    </section>
  );
}

function PrepLastMessages({ d }: { d: LeadDetail }) {
  const msgs = d.timeline.filter((i) => i.kind === "message").slice(-6);
  if (!msgs.length) return null;
  return (
    <section>
      <h3 className="mb-2 text-[14px] font-semibold text-ink">Последние сообщения</h3>
      <ul className="space-y-1">
        {msgs.map((m) => m.kind === "message" && (
          <li key={m.id} className="text-[14px] leading-snug">
            <span className="text-muted tabnums">{formatClock(m.createdAt)} </span>
            <span className={m.direction === "inbound" ? "text-ink" : "text-muted"}>
              {m.direction === "inbound" ? "" : "Мы: "}{m.text}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

// ===== Разбор созвона (в ленте и на экране созвонов) =====
export function CallSummaryView({ s }: { s: CallSummary }) {
  const list = (title: string, items: string[]) =>
    items.length ? (
      <div>
        <p className="text-[13px] font-semibold text-muted">{title}</p>
        <ul className="mt-0.5 list-disc space-y-0.5 pl-5 text-[14px] text-ink">{items.map((x, i) => <li key={i}>{x}</li>)}</ul>
      </div>
    ) : null;
  return (
    <div className="space-y-2.5">
      <p className="text-[14px] leading-relaxed text-ink">{s.brief}</p>
      {s.goal && <div><p className="text-[13px] font-semibold text-muted">Чего хочет</p><p className="text-[14px] text-ink">{s.goal}</p></div>}
      {list("Что для него важно", s.important)}
      {list("Что смущает", s.objections)}
      {list("Договорились", s.agreements)}
      {s.nextStep && <div><p className="text-[13px] font-semibold text-muted">Следующий шаг</p><p className="text-[14px] text-ink">{s.nextStep}</p></div>}
    </div>
  );
}

export function TranscriptButton({ callId }: { callId: number }) {
  const [open, setOpen] = useState(false);
  const q = useQuery({ queryKey: ["call", callId, "full"], queryFn: () => fetchCallItem(callId), enabled: open });
  return (
    <>
      <Button variant="ghost" size="sm" icon={<FileAudio size={15} />} onClick={() => setOpen(true)}>Расшифровка</Button>
      <Modal open={open} onOpenChange={setOpen} title="Расшифровка созвона" wide>
        {q.isPending ? <Loader2 size={20} className="animate-spin text-muted" /> : (
          <div className="whitespace-pre-wrap text-[14px] leading-relaxed text-ink">{q.data?.transcript || "Пусто"}</div>
        )}
      </Modal>
    </>
  );
}
