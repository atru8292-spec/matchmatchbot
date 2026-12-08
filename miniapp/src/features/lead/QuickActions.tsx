import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ListPlus, Plus } from "lucide-react";
import { createDeal, fetchLeadDeals } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { isHandler } from "@/lib/team";
import { productLabel } from "@/features/deals/dealUi";
import { NewTaskDialog } from "@/features/tasks/NewTaskDialog";
import type { DealProduct, LeadDetail } from "@/lib/types";

const OPEN = new Set(["open", "proposal", "contract", "deferred"]);
const btn = "inline-flex h-7 items-center gap-1 rounded-control border border-line px-2.5 text-[13px] font-medium text-ink " +
            "hover:border-ink/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:opacity-50";

// Шапка карточки (Рита 2026-12-08): «В лиды» и «Задача» на виду, без прокрутки до блока «Лиды» и без экрана «Задачи».
// «В лиды» — только если открытого лида нет; тип (подбор или ивент) выбирается одним нажатием.
export function QuickActions({ lead }: { lead: LeadDetail }) {
  const t = useT();
  const qc = useQueryClient();
  const deals = useQuery({ queryKey: ["deals", "lead", lead.phone], queryFn: () => fetchLeadDeals(lead.phone) });
  const [choosing, setChoosing] = useState(false);
  const [task, setTask] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!choosing) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setChoosing(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", close); };
  }, [choosing]);
  const add = useMutation({
    mutationFn: (product: DealProduct) => createDeal(lead.phone, { product, owner: isHandler(lead.owner) ? lead.owner : null }),
    onSuccess: () => {
      setChoosing(false);
      qc.invalidateQueries({ queryKey: ["deals"] });
      qc.invalidateQueries({ queryKey: ["lead", lead.phone] });
      qc.invalidateQueries({ queryKey: ["report"] });
    },
  });
  const hasOpen = (deals.data ?? []).some((d) => OPEN.has(d.status));
  return (
    <div className="ml-auto flex items-center gap-1.5">
      {deals.data && !hasOpen && (
        <div ref={ref} className="relative">
          <button className={btn} aria-expanded={choosing} onClick={() => setChoosing((c) => !c)}>
            <ListPlus size={14} /> {t("deal.add")}
          </button>
          {choosing && (
            <div role="menu" className="absolute right-0 top-9 z-30 w-44 rounded-card border border-line bg-surface p-1 shadow-lift">
              {(["agency", "event"] as DealProduct[]).map((p) => (
                <button key={p} role="menuitem" disabled={add.isPending} onClick={() => add.mutate(p)}
                        className="flex h-9 w-full items-center rounded-[0.5rem] px-3 text-left text-[14px] text-ink hover:bg-elevated disabled:opacity-50">
                  {productLabel(p)}
                </button>
              ))}
              {add.isError && <p className="px-3 pb-1 text-[12px] text-danger">{t("fu.failed")}</p>}
            </div>
          )}
        </div>
      )}
      <button className={btn} onClick={() => setTask(true)}>
        <Plus size={14} /> {t("tasks.add")}
      </button>
      {/* key: новый лид — новый диалог (человек в нем свой) */}
      <NewTaskDialog key={lead.phone} open={task} onOpenChange={setTask} userName={null}
                     preset={{ lead, old: false }} />
    </div>
  );
}
