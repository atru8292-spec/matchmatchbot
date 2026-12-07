import { useEffect, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PageHeader } from "@/components/PageHeader";
import { DownloadButton } from "@/components/DownloadButton";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { downloads, fetchDealsBoard, patchDeal, type DealPatch } from "@/lib/api";
import { profileLine, relativeTime } from "@/lib/format";
import { useT } from "@/lib/i18n";
import type { Deal, DealProduct, DealsBoard, DealStatus } from "@/lib/types";
import { useMediaQuery, DESKTOP } from "@/lib/useMediaQuery";
import { AddLeadDialog } from "./AddLeadDialog";
import { CloseDealDialog, DealStageMenu, dealCurrency, money, productLabel, reasonLabel, stageHint, stageLabel, STAGE_DOT, sumsByProduct } from "./dealUi";

const KEY = (p: DealProduct) => ["deals", "board", p];
// в «Купил» и «Не купил» вручную не кладем: там нужны сумма или причина — карточку переносят туда из другой колонки
const canAddTo = (s: DealStatus) => s !== "won" && s !== "lost";

// «Лиды», бывшие «Сделки» (план Риты; 2026-12-02 переименованы): потенциальные клиенты, две воронки — подбор и ивент. Колонки — этапы, сверху число и сумма.
// Карточку тянем в другой этап; «Купил» спросит сумму и оплату, «Не купил» — причину.
export function DealsScreen({ onOpenLead }: { onOpenLead: (phone: string) => void }) {
  const t = useT();
  const qc = useQueryClient();
  const [product, setProduct] = useState<DealProduct>("agency");
  const { data, isPending, isError, refetch } = useQuery({ queryKey: KEY(product), queryFn: () => fetchDealsBoard(product), refetchInterval: 60_000 });
  const [drag, setDrag] = useState<Deal | null>(null);
  const [over, setOver] = useState<DealStatus | null>(null);
  const [closing, setClosing] = useState<{ deal: Deal; to: "won" | "lost" } | null>(null);
  const [stage, setStage] = useState<DealStatus | null>(null);         // телефон: какой этап открыт
  const [adding, setAdding] = useState<{ status?: DealStatus } | null>(null);   // добавить вручную: кнопкой сверху или в колонку
  const wide = useMediaQuery(DESKTOP);
  useEffect(() => setStage(null), [product]);                           // у ивента другие этапы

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

  const pick = (d: Deal, s: DealStatus) => {
    if (s === "won" || s === "lost") setClosing({ deal: d, to: s });
    else move.mutate({ deal: d, patch: { status: s } });
  };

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
        actions={<div className="flex items-center gap-2">
          <Button size="sm" icon={<Plus size={15} />} onClick={() => setAdding({})}>{t("deal.addBtn")}</Button>
          <DownloadButton onDownload={() => downloads.deals(product)} />
        </div>}
      />
      <AddLeadDialog open={adding !== null} onOpenChange={(o) => !o && setAdding(null)} product={product} status={adding?.status} />
      {isPending ? (
        <div className="flex gap-3 p-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-72 flex-1 rounded-card" />)}</div>
      ) : isError || !data ? (
        <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
      ) : wide ? (
        // компьютер: все этапы сразу, без прокрутки вбок (владелица: «не понятно, что листать влево», 2026-11-27)
        <div className="flex min-h-0 flex-1 flex-col px-4 pb-4 lg:px-6">
          <p className="pb-3 text-[13px] text-muted">{t("deal.dragHint")}</p>
          <div className="grid min-h-0 flex-1 gap-2.5" style={{ gridTemplateColumns: `repeat(${data.stages.length}, minmax(0, 1fr))` }}>
            {data.stages.map((s) => {
              const list = data.deals.filter((d) => d.status === s);
              return (
                <section key={s}
                         onDragOver={(e) => { e.preventDefault(); setOver(s); }}
                         onDragLeave={() => setOver((o) => (o === s ? null : o))}
                         onDrop={() => drop(s)}
                         className={cn("flex min-w-0 flex-col rounded-card bg-elevated/70 transition-shadow duration-150 ease-standard",
                                       over === s && "ring-2 ring-primary/40")}>
                  <StageHead s={s} list={list} product={product} />
                  <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto px-2 pb-3">
                    {list.map((d) => (
                      <li key={d.id} draggable onDragStart={() => setDrag(d)} onDragEnd={() => setDrag(null)}>
                        <DealCard d={d} onOpen={() => onOpenLead(d.phone)} draggable
                                  menu={<DealStageMenu deal={d} onPick={(to) => pick(d, to)} />} />
                      </li>
                    ))}
                    {canAddTo(s) && (
                      <li>
                        <button onClick={() => setAdding({ status: s })}
                                className="flex h-9 w-full items-center justify-center gap-1 rounded-control border border-dashed border-line text-[13px] font-medium text-muted hover:border-ink/30 hover:text-ink">
                          <Plus size={14} /> {t("deal.addHere")}
                        </button>
                      </li>
                    )}
                  </ul>
                </section>
              );
            })}
          </div>
          {data.deals.length === 0 && <p className="pt-3 text-[14px] text-muted">{t("deal.emptyBoard")}</p>}
        </div>
      ) : (
        // телефон: сверху этапы с числом, под ними сделки этапа; этап меняется кнопкой на карточке
        <div className="flex min-h-0 flex-1 flex-col">
          <nav className="flex gap-2 overflow-x-auto px-4 pb-3" role="tablist">
            {data.stages.map((s) => {
              const n = data.deals.filter((d) => d.status === s).length;
              const on = s === (stage ?? data.stages[0]);
              return (
                <button key={s} role="tab" aria-selected={on} onClick={() => setStage(s)}
                        className={cn("flex h-9 shrink-0 items-center gap-1.5 rounded-control px-3 text-[13px] font-medium",
                                      on ? "bg-rail text-on-rail" : "bg-surface text-muted ring-1 ring-inset ring-line")}>
                  <span className={cn("h-2 w-2 rounded-full", STAGE_DOT[s])} />
                  {stageLabel(s, product)}
                  <span className={cn("tabnums", on ? "text-on-rail/70" : "text-muted")}>{n}</span>
                </button>
              );
            })}
          </nav>
          {(() => {
            const s = stage ?? data.stages[0];
            const list = data.deals.filter((d) => d.status === s);
            return (
              <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-4">
                <StageHead s={s} list={list} product={product} flat />
                {canAddTo(s) && (
                  <Button size="sm" variant="secondary" icon={<Plus size={15} />} className="mb-3" onClick={() => setAdding({ status: s })}>{t("deal.addHere")}</Button>
                )}
                {list.length === 0 ? <p className="py-6 text-[14px] text-muted">{t("deal.emptyStage")}</p> : (
                  <ul className="space-y-2">
                    {list.map((d) => (
                      <li key={d.id}>
                        <DealCard d={d} onOpen={() => onOpenLead(d.phone)}
                                  menu={<DealStageMenu deal={d} onPick={(to) => pick(d, to)} />} />
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            );
          })()}
        </div>
      )}
      {closing && (
        <CloseDealDialog deal={closing.deal} to={closing.to} pending={move.isPending} onClose={() => setClosing(null)}
                         onSave={(p) => move.mutate({ deal: closing.deal, patch: { status: closing.to, ...p } })} />
      )}
    </div>
  );
}


// Шапка этапа: название, сколько сделок, что значит этап, сумма с подписью. Купил: сколько пришло из суммы
// договоров; открытые этапы: «На сумму»; «Не купил» и «Отложил» без суммы (UX-ревью 2026-11-27).
function StageHead({ s, list, flat, product }: { s: DealStatus; list: Deal[]; flat?: boolean; product: DealProduct }) {
  const t = useT();
  const sums = sumsByProduct(list);
  const received = s === "won"
    ? sumsByProduct(list.filter((d) => d.paidAmount).map((d) => ({ ...d, amount: d.paidAmount })))
    : [];
  const showSum = s !== "lost" && s !== "deferred" && sums.length > 0;
  const line = (xs: [DealProduct, string][]) => xs.map(([, v]) => v).join(", ");
  return (
    <header className={flat ? "pb-3" : "px-3 pb-2.5 pt-3"}>
      <div className="flex items-center gap-2">
        <span className={cn("h-2 w-2 shrink-0 rounded-full", STAGE_DOT[s])} />
        <h2 className="min-w-0 text-[14px] font-semibold leading-snug text-ink">{stageLabel(s, product)}</h2>
        <span className="ml-auto text-[13px] font-semibold text-muted tabnums">{list.length}</span>
      </div>
      <p className={cn("mt-0.5 text-[12px] leading-snug text-muted", !flat && "line-clamp-2 min-h-[2.75em]")}>{stageHint(s, product)}</p>
      <p className={cn("mt-1 text-[12px] text-muted", !flat && "min-h-[1.375em]")}>
        {showSum && (s === "won"
          ? t("deal.receivedOf", { got: line(received) || money(0, list[0] ? dealCurrency(list[0]) : "USD"), total: line(sums) })
          : <>{t("deal.onSum")} <span className="font-semibold text-ink tabnums">{line(sums)}</span></>)}
      </p>
    </header>
  );
}

function DealCard({ d, onOpen, draggable, menu }: { d: Deal; onOpen: () => void; draggable?: boolean; menu?: ReactNode }) {
  const t = useT();
  return (
    <div className={cn("rounded-control border border-line bg-surface p-2.5 transition-colors duration-150 ease-standard hover:border-ink/25",
                       draggable && "cursor-grab active:cursor-grabbing")}>
      <button onClick={onOpen} className="block w-full text-left">
        <span className="block truncate text-[14px] font-medium text-ink">{d.lead.name || t("common.noName")}</span>
        {profileLine(d.lead) && <span className="mt-0.5 block truncate text-[12px] text-muted">{profileLine(d.lead)}</span>}
        <span className="mt-1.5 flex flex-wrap items-center gap-x-2 text-[12px]">
          {d.amount != null && <span className="font-semibold text-ink tabnums">{money(d.amount, dealCurrency(d))}</span>}
          {d.paidAmount != null && <span className="text-success tabnums">{t("deal.paid", { sum: money(d.paidAmount, dealCurrency(d)) })}</span>}
          {d.status === "lost" && d.lostReason && <span className="text-muted">{reasonLabel(d.lostReason)}</span>}
        </span>
        {(d.owner || d.stageChangedAt) && (
          <span className="mt-1 block truncate text-[12px] text-muted">
            {[d.owner ? t("common.handledBy", { name: d.owner }) : null,
              d.stageChangedAt ? t("deal.onStage", { time: relativeTime(d.stageChangedAt) }) : null].filter(Boolean).join(", ")}
          </span>
        )}
      </button>
      {menu && <div className="mt-2">{menu}</div>}
    </div>
  );
}
