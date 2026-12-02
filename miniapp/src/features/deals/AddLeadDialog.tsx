import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { createDeal } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { isHandler } from "@/lib/team";
import type { DealProduct, DealStatus } from "@/lib/types";
import { PersonPicker } from "@/features/people/PersonPicker";
import { NewLeadDialog } from "@/features/leads/NewLeadDialog";
import { productLabel, stageLabel } from "./dealUi";

// «Лиды» (2026-12-02: «вместо сделки там лиды… и чтобы самой добавлять»): найти человека, в том числе из «Старых
// клиентов», и добавить его в лиды текущей воронки. Бот добавляет сам, когда записал на звонок.
// status — сразу в эту колонку доски («+ Добавить» внизу колонки, 2026-12-02); без него — в первый этап
export function AddLeadDialog({ open, onOpenChange, product, status }: {
  open: boolean; onOpenChange: (o: boolean) => void; product: DealProduct; status?: DealStatus;
}) {
  const t = useT();
  const qc = useQueryClient();
  const [creating, setCreating] = useState(false);     // нет в поиске — создать нового и сразу в лиды
  const add = useMutation({
    mutationFn: ({ phone, owner }: { phone: string; owner?: string | null }) =>
      createDeal(phone, { product, status, owner: isHandler(owner ?? null) ? owner ?? null : null }),
    onSuccess: () => {
      for (const k of ["deals", "report", "lead", "leads"]) qc.invalidateQueries({ queryKey: [k] });
      onOpenChange(false);
    },
  });
  return (
    <Dialog.Root open={open} onOpenChange={(o) => { if (!o) add.reset(); onOpenChange(o); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[min(92vw,26rem)] -translate-x-1/2 -translate-y-1/2 rounded-card border border-line bg-surface p-5 shadow-lift focus:outline-none">
          <Dialog.Title className="font-display text-lg font-semibold text-ink">
            {t("deal.addTitle", { product: status ? `${productLabel(product)}, ${stageLabel(status)}` : productLabel(product) })}
          </Dialog.Title>
          <Dialog.Description className="mb-4 mt-1 text-sm text-muted">{t("deal.addHint")}</Dialog.Description>
          {open && <PersonPicker disabled={add.isPending} onPick={({ lead }) => add.mutate({ phone: lead.phone, owner: lead.owner })} />}
          <button type="button" onClick={() => setCreating(true)}
                  className="mt-3 text-[13px] font-medium text-primary hover:underline">{t("deal.createNew")}</button>
          {add.isError && <p className="mt-2 text-[13px] text-danger">{t("deal.addFailed")}</p>}
          <div className="mt-4 flex justify-end">
            <Dialog.Close asChild><Button variant="secondary" size="sm">{t("common.cancel")}</Button></Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
      <NewLeadDialog open={creating} onOpenChange={setCreating}
                     defaults={{ interest: product === "event" ? "event" : "agency" }}
                     onPick={(phone) => { setCreating(false); add.mutate({ phone }); }} />
    </Dialog.Root>
  );
}
