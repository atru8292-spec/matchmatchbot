import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PageHeader } from "@/components/PageHeader";
import { DownloadButton } from "@/components/DownloadButton";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { downloads, fetchDealsBoard, patchDeal, type DealPatch } from "@/lib/api";
import { initials, profileLine, relativeTime } from "@/lib/format";
import { useT } from "@/lib/i18n";
import type { Deal, DealProduct, DealsBoard, DealStatus } from "@/lib/types";
import { CloseDealDialog, money, moneyLine, productLabel, reasonLabel, stageLabel, STAGE_COLUMN, STAGE_DOT } from "./dealUi";

const KEY = (p: DealProduct) => ["deals", "board", p];

// «Сделки» (план Риты): две воронки — подбор и ивент. Колонки — этапы, сверху число и сумма.
// Карточку тянем в другой этап; «Купил» спросит сумму и оплату, «Не купил» — причину.
export function DealsScreen({ onOpenLead }: { onOpenLead: (phone: string) => void }) {
  const t = useT();
  const qc = useQueryClient();
  const [product, setProduct] = useState<DealProduct>("agency");
  const { data, isPending, isError, refetch } = useQuery({ queryKey: KEY(product), queryFn: () => fetchDealsBoard(product), refetchInterval: 60_000 });
  const [drag, setDrag] = useState<Deal | null>(null);
  const [over, setOver] = useState<DealStatus | null>(null);
  const [closing, setClosing] = useState<{ deal: Deal; to: "won" | "lost" } | null>(null);

  const move = useMutation({
    mutationFn: (v: { deal: Deal; patch: DealPatch }) => patchDeal(v.deal.id, v.patch),
    onMutate: async (v) => {
      await qc.cancelQueries({ queryKey: KEY(product) });
      const prev = qc.getQueryData<DealsBoard>(KEY(product));
      if (prev && v.patch.status) {
        qc.setQueryData<DealsBoard>(KEY(product), {
          ...prev, deals: prev.deals.map((d) => (d.id === v.deal.id ? { ...d, ...v.patch, status: v.patch.status! } as Deal : d)),
        });
      }
      return { prev };
    },
    onError: (_e, _v, ctx) => { if (ctx?.prev) qc.setQueryData(KEY(product), ctx.prev); },
    onSettled: () => { qc.invalidateQueries({ queryKey: ["deals"] }); qc.invalidateQueries({ queryKey: ["report"] }); setClosing(null); },
  });

  const drop = (s: DealStatus) => {
    setOver(null);
    const d = drag;
    setDrag(null);
    if (!d || d.status === s) return;
    if (s === "won" || s === "lost") setClosing({ deal: d, to: s });
    else move.mutate({ deal: d, patch: { status: s } });
  };

  return (
    <div className="flex h-full flex-col">
      <PageHeader<DealProduct>
        bleed title={t("deal.title")}
        tabs={[{ id: "agency", label: productLabel("agency") }, { id: "event", label: productLabel("event") }]}
        tab={product} onTab={setProduct}
        actions={<DownloadButton onDownload={() => downloads.deals(product)} />}
      />
      {isPending ? (
        <div className="flex gap-3 p-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-72 w-64 rounded-card" />)}</div>
      ) : isError || !data ? (
        <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
      ) : (
        <div className="flex min-h-0 flex-1 gap-3 overflow-x-auto p-4">
          {data.stages.map((s) => {
            const list = data.deals.filter((d) => d.status === s);
            const sums = moneyLine(list.filter((d) => d.amount).map((d) => ({ currency: d.currency || "", amount: d.amount! })));
            return (
              <section key={s}
                       onDragOver={(e) => { e.preventDefault(); setOver(s); }}
                       onDragLeave={() => setOver((o) => (o === s ? null : o))}
                       onDrop={() => drop(s)}
                       className={cn("flex w-[268px] shrink-0 flex-col rounded-panel transition-shadow duration-150 ease-standard",
                                     STAGE_COLUMN[s], over === s && "ring-2 ring-primary/40")}>
                <header className="px-4 pb-3 pt-4">
                  <div className="flex items-center gap-2">
                    <span className={cn("h-2 w-2 rounded-full", STAGE_DOT[s])} />
                    <h2 className="text-[15px] font-semibold text-ink">{stageLabel(s)}</h2>
                    <span className="ml-auto grid h-6 min-w-6 place-items-center rounded-full bg-surface/80 px-1.5 text-[12px] font-semibold text-ink tabnums">{list.length}</span>
                  </div>
                  <p className="mt-1 h-5 truncate font-display text-[15px] font-semibold text-ink/80 tabnums">{sums}</p>
                </header>
                <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto px-2 pb-3">
                  {list.map((d) => (
                    <li key={d.id} draggable onDragStart={() => setDrag(d)} onDragEnd={() => setDrag(null)}>
                      <button onClick={() => onOpenLead(d.phone)}
                              className="w-full cursor-grab rounded-[14px] bg-surface p-3 text-left shadow-soft transition-shadow duration-150 ease-standard hover:shadow-lift active:cursor-grabbing">
                        <div className="flex items-center gap-2">
                          <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-elevated text-[11px] font-semibold text-muted">
                            {initials(d.lead.name, d.phone)}
                          </span>
                          <span className="min-w-0 flex-1 truncate text-[14px] font-medium text-ink">{d.lead.name || t("common.noName")}</span>
                        </div>
                        {profileLine(d.lead) && <p className="mt-1 truncate text-[12px] text-muted">{profileLine(d.lead)}</p>}
                        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 text-[12px]">
                          {d.amount != null && <span className="font-semibold text-ink tabnums">{money(d.amount, d.currency)}</span>}
                          {d.paidAmount != null && <span className="text-success tabnums">{t("deal.paid", { sum: money(d.paidAmount, null) })}</span>}
                          {d.status === "lost" && d.lostReason && <span className="text-muted">{reasonLabel(d.lostReason)}</span>}
                          <span className="ml-auto text-muted">{d.owner || ""}{d.stageChangedAt ? ` · ${relativeTime(d.stageChangedAt)}` : ""}</span>
                        </div>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            );
          })}
          {data.deals.length === 0 && (
            <p className="self-center px-6 text-[14px] text-muted">{t("deal.emptyBoard")}</p>
          )}
        </div>
      )}
      {closing && (
        <CloseDealDialog deal={closing.deal} to={closing.to} pending={move.isPending} onClose={() => setClosing(null)}
                         onSave={(p) => move.mutate({ deal: closing.deal, patch: { status: closing.to, ...p } })} />
      )}
    </div>
  );
}
