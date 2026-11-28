import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, Loader2 } from "lucide-react";
import * as Dialog from "@radix-ui/react-dialog";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { fetchPipeline, setStage } from "@/lib/api";
import { ClientPrompt, parseAmount } from "@/features/calls/callUi";
import { callWhen, initials, profileLine, relativeTime, waitedLabel, waitedTone } from "@/lib/format";
import { getLang, useT, type Key } from "@/lib/i18n";
import type { FunnelStage, Lead, PipelineColumn } from "@/lib/types";

const WAIT = { calm: "text-muted", warn: "text-accent-ink", late: "text-danger" } as const;

// Подписи колонок приходят с сервера по-русски; для английского — словарь по ключу колонки.
const COLUMN_KEY: Record<string, Key> = {
  new: "pipe.new", photo: "pipe.photo", qualified: "pipe.qualified", pitched: "pipe.pitched",
  call: "pipe.call", bought: "pipe.bought", lost: "pipe.lost", rejected: "pipe.rejected",
};
function columnLabel(col: PipelineColumn, t: (k: Key) => string): string {
  if (getLang() === "ru") return col.label;
  const key = COLUMN_KEY[col.key];
  return key ? t(key) : col.label;
}

// Воронка: колонки этапов, карточку тянем мышкой в другой этап. «Купил» спросит сумму, «Не купил» — почему.
export function PipelineBoard({ onOpen, selected }: { onOpen: (phone: string) => void; selected: string | null }) {
  const t = useT();
  const qc = useQueryClient();
  // «Новые» — только кто писал за 30 дней; старые из WhatsApp по кнопке под колонкой
  const [showOld, setShowOld] = useState(false);
  const KEY = ["pipeline", showOld ? "old" : "active"];
  const { data, isPending, isError, refetch } = useQuery({ queryKey: KEY, queryFn: () => fetchPipeline(showOld), refetchInterval: 30_000 });
  const [drag, setDrag] = useState<{ phone: string; from: string } | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [ask, setAsk] = useState<{ lead: Lead; col: PipelineColumn } | null>(null);
  const [clientAsk, setClientAsk] = useState<string | null>(null);

  const move = useMutation({
    mutationFn: (v: { phone: string; col: PipelineColumn; reason?: string; amount?: number; stage?: FunnelStage }) =>
      setStage(v.phone, v.stage ?? v.col.stage, { reason: v.reason, amount: v.amount }),
    onMutate: async (v) => {
      await qc.cancelQueries({ queryKey: ["pipeline"] });
      const prev = qc.getQueryData<PipelineColumn[]>(KEY);
      if (prev) {
        const lead = prev.flatMap((c) => c.leads).find((l) => l.phone === v.phone);
        qc.setQueryData<PipelineColumn[]>(KEY, prev.map((c) => {
          const leads = c.leads.filter((l) => l.phone !== v.phone);
          if (c.key === v.col.key && lead) leads.unshift({ ...lead, funnelStage: v.col.stage, funnelStageLabel: v.col.label });
          return { ...c, leads, count: c.count - (c.leads.length - leads.length) + (c.key === v.col.key && lead ? 1 : 0) };
        }));
      }
      return { prev };
    },
    onError: (_e, _v, ctx) => { if (ctx?.prev) qc.setQueryData(KEY, ctx.prev); },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["pipeline"] }); qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["deals"] }); qc.invalidateQueries({ queryKey: ["report"] });
    },
  });

  const drop = (col: PipelineColumn) => {
    setOver(null);
    if (!drag || drag.from === col.key) return;
    const lead = data?.flatMap((c) => c.leads).find((l) => l.phone === drag.phone);
    setDrag(null);
    if (!lead) return;
    if (col.key === "bought" || col.key === "lost") setAsk({ lead, col });
    else move.mutate({ phone: lead.phone, col });
  };

  if (isPending) return <div className="flex gap-3 p-5">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-80 w-64 rounded-card" />)}</div>;
  if (isError || !data) return <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />;

  return (
    <div className="flex h-full gap-3 overflow-x-auto p-4">
      {data.map((col) => (
        <section key={col.key}
                 onDragOver={(e) => { e.preventDefault(); setOver(col.key); }}
                 onDragLeave={() => setOver((o) => (o === col.key ? null : o))}
                 onDrop={() => drop(col)}
                 className={cn("flex min-w-[150px] flex-1 flex-col rounded-card bg-elevated/60 transition-colors duration-150 ease-standard",
                               over === col.key && "bg-primary/10 ring-2 ring-primary/30")}>
          <header className="flex items-baseline justify-between px-3 pb-2 pt-3">
            <h2 className={cn("text-[14px] font-semibold", col.key === "bought" ? "text-success" : col.key === "lost" ? "text-muted" : "text-ink")}>
              {columnLabel(col, t)}
            </h2>
            <span className="text-[13px] text-muted tabnums">{col.count}</span>
          </header>
          <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto px-2 pb-3">
            {col.leads.map((l) => (
              <li key={l.phone} draggable onDragStart={() => setDrag({ phone: l.phone, from: col.key })} onDragEnd={() => setDrag(null)}>
                <button onClick={() => onOpen(l.phone)}
                        className={cn("w-full cursor-grab rounded-[10px] border bg-surface p-2.5 text-left shadow-soft active:cursor-grabbing",
                                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
                                      l.phone === selected ? "border-primary" : "border-line hover:border-primary/40")}>
                  <div className="flex items-center gap-2">
                    <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-elevated text-[11px] font-semibold text-muted">
                      {initials(l.name || l.whatsappName, l.phone)}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-[14px] font-medium text-ink">{l.name || l.whatsappName || t("common.noName")}</span>
                  </div>
                  {profileLine(l) && <p className="mt-1 truncate text-[12px] text-muted">{profileLine(l)}</p>}
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-2 text-[12px]">
                    {l.videocallAt && new Date(l.videocallAt).getTime() > Date.now() && (
                      <span className="inline-flex items-center gap-1 text-primary"><CalendarClock size={12} />{callWhen(l.videocallAt)}</span>
                    )}
                    {l.waitingSince ? (
                      <span className={cn("font-semibold", WAIT[waitedTone(l.waitingSince)])}>{t("board.waits", { time: waitedLabel(l.waitingSince) })}</span>
                    ) : (
                      <span className="text-muted">{relativeTime(l.lastMessageAt)}</span>
                    )}
                    {(l.owner || l.videocallAssignee) && <span className="ml-auto text-muted">{l.owner || l.videocallAssignee}</span>}
                  </div>
                </button>
              </li>
            ))}
            {col.key === "new" && (col.older ?? 0) > 0 && (
              <li>
                <button onClick={() => setShowOld(true)}
                        className="w-full rounded-[10px] px-2 py-2 text-center text-[13px] text-muted hover:bg-surface hover:text-ink">
                  {t("board.showOld", { n: col.older ?? 0 })}
                </button>
              </li>
            )}
            {col.key === "new" && showOld && (
              <li>
                <button onClick={() => setShowOld(false)}
                        className="w-full rounded-[10px] px-2 py-2 text-center text-[13px] text-muted hover:bg-surface hover:text-ink">
                  {t("board.hideOld")}
                </button>
              </li>
            )}
          </ul>
        </section>
      ))}
      {ask && <ResultDialog ask={ask} pending={move.isPending} onClose={() => setAsk(null)}
                            onSave={(extra) => {
                              move.mutate({ phone: ask.lead.phone, col: ask.col, ...extra });
                              if (ask.col.key === "bought" && !ask.lead.isClient) setClientAsk(ask.lead.phone);
                              setAsk(null);
                            }} />}
      {clientAsk && <ClientPrompt phone={clientAsk} open onClose={() => setClientAsk(null)} />}
    </div>
  );
}

function ResultDialog({ ask, pending, onClose, onSave }: {
  ask: { lead: Lead; col: PipelineColumn }; pending: boolean; onClose: () => void;
  onSave: (extra: { reason?: string; amount?: number; stage?: FunnelStage }) => void;
}) {
  const t = useT();
  const bought = ask.col.key === "bought";
  const [v, setV] = useState("");
  // что купил — подбор или билет (сделка в своей воронке, план Риты); по умолчанию — по интересу
  const [what, setWhat] = useState<"agency" | "event">(ask.lead.interest === "event" ? "event" : "agency");
  const who = ask.lead.name || t("common.lead");
  return (
    <Dialog.Root open onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[min(92vw,24rem)] -translate-x-1/2 -translate-y-1/2 rounded-card border border-line bg-surface p-5 shadow-lift focus:outline-none">
          <Dialog.Title className="font-display text-lg font-semibold text-ink">
            {bought ? t("board.bought", { name: who }) : t("board.notBought", { name: who })}
          </Dialog.Title>
          {bought && (
            <div className="mt-4 flex gap-1.5">
              {(["agency", "event"] as const).map((p) => (
                <button key={p} type="button" aria-pressed={what === p} onClick={() => setWhat(p)}
                        className={cn("h-8 rounded-control border px-3 text-[13px] font-medium", what === p ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
                  {t(p === "agency" ? "deal.p.agency" : "deal.p.event")}
                </button>
              ))}
            </div>
          )}
          <label className="mt-4 block">
            <span className="mb-1 block text-sm text-muted">{bought ? t("common.amountOpt") : t("common.whyOpt")}</span>
            <input autoFocus value={v} onChange={(e) => setV(e.target.value)} inputMode={bought ? "decimal" : "text"}
                   placeholder={bought ? "" : t("common.whyPh")}
                   className="h-11 w-full rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" />
          </label>
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
            <Button size="sm" disabled={pending} onClick={() => onSave(bought
              ? { amount: parseAmount(v), stage: what === "event" ? "event_attended" : "client_agency" }
              : { reason: v.trim() || undefined })}>
              {pending ? <Loader2 size={16} className="animate-spin" /> : t("common.save")}
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
