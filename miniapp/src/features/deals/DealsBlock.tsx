import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { cn } from "@/lib/cn";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { isHandler } from "@/lib/team";
import { addDealPayment, createDeal, deleteDeal, deleteDealPayment, fetchLeadDeals, patchDeal, type DealPatch } from "@/lib/api";
import { relativeTime } from "@/lib/format";
import { locale, useT } from "@/lib/i18n";
import type { Deal, DealPayment, DealProduct, DealStatus, LeadDetail } from "@/lib/types";
import { CloseDealDialog, DealStageMenu, PaymentDialog, dealCurrency, money, productLabel, reasonLabel } from "./dealUi";

// «Сделки» в карточке лида (план Риты): у человека может быть несколько — подбор и ивент отдельно.
// Этап меняется бейджем; «Купил» спросит сумму и оплату, «Не купил» — причину.
export function DealsBlock({ lead }: { lead: LeadDetail }) {
  const t = useT();
  const qc = useQueryClient();
  const key = ["deals", "lead", lead.phone];
  const { data } = useQuery({ queryKey: key, queryFn: () => fetchLeadDeals(lead.phone) });
  const [closing, setClosing] = useState<{ deal: Deal; to: "won" | "lost" } | null>(null);
  const [adding, setAdding] = useState(false);
  const [toDelete, setToDelete] = useState<Deal | null>(null);
  const [paying, setPaying] = useState<Deal | null>(null);
  const [payToDelete, setPayToDelete] = useState<{ deal: Deal; p: DealPayment } | null>(null);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["deals"] });
    qc.invalidateQueries({ queryKey: ["lead", lead.phone] });
    qc.invalidateQueries({ queryKey: ["report"] });
  };
  const patch = useMutation({
    mutationFn: (v: { id: string; patch: DealPatch }) => patchDeal(v.id, v.patch),
    onSuccess: () => { setClosing(null); refresh(); },
  });
  const add = useMutation({
    mutationFn: (product: DealProduct) => createDeal(lead.phone, { product, owner: isHandler(lead.owner) ? lead.owner : null }),
    onSuccess: () => { setAdding(false); refresh(); },
  });
  const del = useMutation({ mutationFn: (id: string) => deleteDeal(id), onSuccess: refresh });
  const pay = useMutation({
    mutationFn: (v: { id: string; amount: number; paidAt: string }) => addDealPayment(v.id, { amount: v.amount, paidAt: v.paidAt }),
    onSuccess: () => { setPaying(null); refresh(); },
  });
  const delPay = useMutation({ mutationFn: (v: { id: string; pid: number }) => deleteDealPayment(v.id, v.pid), onSuccess: refresh });

  const pick = (deal: Deal, s: DealStatus) => {
    if (s === "won" || s === "lost") setClosing({ deal, to: s });
    else patch.mutate({ id: deal.id, patch: { status: s } });
  };
  const deals = data ?? [];

  return (
    <section>
      <div className="flex items-center justify-between pb-1.5">
        <h2 className="text-[14px] font-semibold text-ink">{t("deal.title")}</h2>
        <button onClick={() => setAdding((a) => !a)} aria-expanded={adding}
                className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline">
          <Plus size={14} /> {t("deal.add")}
        </button>
      </div>
      {adding && (
        <div className="mb-2 flex gap-1.5">
          {(["agency", "event"] as DealProduct[]).map((p) => (
            <button key={p} disabled={add.isPending} onClick={() => add.mutate(p)}
                    className="h-8 rounded-control border border-line px-3 text-[13px] font-medium text-ink hover:border-primary hover:text-primary">
              {productLabel(p)}
            </button>
          ))}
        </div>
      )}
      {deals.length === 0 ? (
        <p className="text-[14px] text-muted">{t("deal.none")}</p>
      ) : (
        <ul className="divide-y divide-line rounded-card border border-line bg-surface">
          {deals.map((d) => (
            <li key={d.id} className="group px-3 py-2.5">
              <div className="flex items-center gap-2">
                <span className="text-[14px] font-medium text-ink">{productLabel(d.product)}</span>
                {d.eventDate && <span className="text-[12px] text-muted">
                  {new Date(d.eventDate.slice(0, 10) + "T12:00:00").toLocaleDateString(locale(), { day: "numeric", month: "long" })}
                </span>}
                <span className="ml-auto"><DealStageMenu deal={d} onPick={(s) => pick(d, s)} /></span>
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-x-2 text-[13px] text-muted">
                {d.amount != null && <span className="text-ink tabnums">{money(d.amount, dealCurrency(d))}</span>}
                {d.paidAmount != null && (
                  <span className={cn("tabnums", d.amount != null && d.paidAmount < d.amount ? "text-ink" : "text-success")}>
                    {d.amount != null && d.paidAmount >= d.amount ? t("deal.paidFull")
                      : d.amount != null ? t("deal.paidLeft", { sum: money(d.paidAmount, dealCurrency(d)), left: money(d.amount - d.paidAmount, dealCurrency(d)) })
                      : t("deal.paid", { sum: money(d.paidAmount, dealCurrency(d)) })}
                  </span>
                )}
                {d.status === "won" && !(d.amount != null && d.paidAmount != null && d.paidAmount >= d.amount) && (
                  <button onClick={() => setPaying(d)} className="font-medium text-primary hover:underline">{t("deal.addPayment")}</button>
                )}
                {d.status === "lost" && d.lostReason && <span>{reasonLabel(d.lostReason)}{d.notes ? `: ${d.notes}` : ""}</span>}
                {d.owner && <span>{t("common.handledBy", { name: d.owner })}</span>}
                {d.closedAt && <span>{relativeTime(d.closedAt)}</span>}
                <button onClick={() => setToDelete(d)} aria-label={t("deal.delete")}
                        className="ml-auto text-muted opacity-0 hover:text-danger group-hover:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-60">
                  <Trash2 size={14} />
                </button>
              </div>
              {(d.payments?.length ?? 0) > 0 && (
                <ul aria-label={t("deal.payments")} className="mt-1.5 space-y-0.5">
                  {d.payments!.map((p) => (
                    <li key={p.id} className="group/pay flex items-center gap-2 text-[13px] text-muted">
                      <span className="w-16 shrink-0">
                        {p.paidAt ? new Date(p.paidAt).toLocaleDateString(locale(), { day: "numeric", month: "short" }) : ""}
                      </span>
                      <span className="tabnums text-ink">{money(p.amount, dealCurrency(d))}</span>
                      {p.createdBy && <span>{p.createdBy}</span>}
                      <button onClick={() => setPayToDelete({ deal: d, p })} aria-label={t("deal.payDelete")}
                              className="ml-auto text-muted opacity-0 hover:text-danger group-hover/pay:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-60">
                        <Trash2 size={13} />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
      <ConfirmDialog open={toDelete !== null} onOpenChange={(o) => !o && setToDelete(null)}
                     title={t("deal.deleteQ")} confirmLabel={t("deal.delete")} danger
                     onConfirm={() => { if (toDelete) del.mutate(toDelete.id); setToDelete(null); }} />
      <ConfirmDialog open={payToDelete !== null} onOpenChange={(o) => !o && setPayToDelete(null)}
                     title={t("deal.payDeleteQ")} confirmLabel={t("deal.payDelete")} danger
                     onConfirm={() => { if (payToDelete) delPay.mutate({ id: payToDelete.deal.id, pid: payToDelete.p.id }); setPayToDelete(null); }} />
      {paying && (
        <PaymentDialog deal={paying} pending={pay.isPending} onClose={() => setPaying(null)}
                       onSave={(v) => pay.mutate({ id: paying.id, ...v })} />
      )}
      {closing && (
        <CloseDealDialog deal={closing.deal} to={closing.to} pending={patch.isPending} onClose={() => setClosing(null)}
                         onSave={(p) => patch.mutate({ id: closing.deal.id, patch: { status: closing.to, ...p } })} />
      )}
    </section>
  );
}
