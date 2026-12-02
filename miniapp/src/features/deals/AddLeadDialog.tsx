import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { createDeal, fetchLeads } from "@/lib/api";
import { formatPhone, profileLine } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { isHandler } from "@/lib/team";
import { useDebounced } from "@/lib/useDebounced";
import type { DealProduct, Lead } from "@/lib/types";
import { productLabel } from "./dealUi";

// «Лиды» (2026-12-02: «вместо сделки там лиды… и чтобы самой добавлять»): найти человека и добавить его
// в лиды текущей воронки (подбор или ивент). Бот добавляет сам, когда записал на звонок.
export function AddLeadDialog({ open, onOpenChange, product }: {
  open: boolean; onOpenChange: (o: boolean) => void; product: DealProduct;
}) {
  const t = useT();
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const q = useDebounced(search, 250);
  const { data, isFetching } = useQuery({
    queryKey: ["leads", "pick", q], enabled: open && q.trim().length > 1,
    queryFn: () => fetchLeads({ search: q.trim(), sort: "recent", limit: 8, clients: true }),
    placeholderData: keepPreviousData,
  });
  const add = useMutation({
    mutationFn: (l: Lead) => createDeal(l.phone, { product, owner: isHandler(l.owner ?? null) ? l.owner ?? null : null }),
    onSuccess: () => {
      for (const k of ["deals", "report", "lead"]) qc.invalidateQueries({ queryKey: [k] });
      setSearch(""); onOpenChange(false);
    },
  });
  const list = q.trim().length > 1 ? data?.leads ?? [] : [];
  return (
    <Dialog.Root open={open} onOpenChange={(o) => { if (!o) setSearch(""); onOpenChange(o); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[min(92vw,26rem)] -translate-x-1/2 -translate-y-1/2 rounded-card border border-line bg-surface p-5 shadow-lift focus:outline-none">
          <Dialog.Title className="font-display text-lg font-semibold text-ink">
            {t("deal.addTitle", { product: productLabel(product) })}
          </Dialog.Title>
          <Dialog.Description className="mt-1 text-sm text-muted">{t("deal.addHint")}</Dialog.Description>
          <Input className="mt-4 h-10" autoFocus value={search} onChange={(e) => setSearch(e.target.value)}
                 placeholder={t("common.nameOrPhone")} inputMode="search" leading={<Search size={17} />} />
          <ul className="mt-2 max-h-72 divide-y divide-line overflow-y-auto">
            {list.map((l) => (
              <li key={l.phone}>
                <button disabled={add.isPending} onClick={() => add.mutate(l)}
                        className="flex w-full flex-col items-start px-1 py-2.5 text-left hover:bg-elevated/60 disabled:opacity-60">
                  <span className="text-[14px] font-medium text-ink">{l.name || l.whatsappName || formatPhone(l.phone)}</span>
                  <span className="text-[12px] text-muted">{profileLine(l) || formatPhone(l.phone)}</span>
                </button>
              </li>
            ))}
            {q.trim().length > 1 && !isFetching && list.length === 0 && (
              <li className="px-1 py-3 text-[14px] text-muted">{t("common.nobodyFound")}</li>
            )}
          </ul>
          {add.isError && <p className="mt-2 text-[13px] text-danger">{t("deal.addFailed")}</p>}
          <div className="mt-4 flex justify-end">
            <Dialog.Close asChild><Button variant="secondary" size="sm">{t("common.cancel")}</Button></Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
