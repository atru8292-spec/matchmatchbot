import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { createDeal } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { isHandler } from "@/lib/team";
import type { DealProduct } from "@/lib/types";
import { PersonPicker, type PickedPerson } from "@/features/people/PersonPicker";
import { productLabel } from "./dealUi";

// «Лиды» (2026-12-02: «вместо сделки там лиды… и чтобы самой добавлять»): найти человека, в том числе из «Старых
// клиентов», и добавить его в лиды текущей воронки. Бот добавляет сам, когда записал на звонок.
export function AddLeadDialog({ open, onOpenChange, product }: {
  open: boolean; onOpenChange: (o: boolean) => void; product: DealProduct;
}) {
  const t = useT();
  const qc = useQueryClient();
  const add = useMutation({
    mutationFn: ({ lead }: PickedPerson) => createDeal(lead.phone, { product, owner: isHandler(lead.owner ?? null) ? lead.owner ?? null : null }),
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
            {t("deal.addTitle", { product: productLabel(product) })}
          </Dialog.Title>
          <Dialog.Description className="mb-4 mt-1 text-sm text-muted">{t("deal.addHint")}</Dialog.Description>
          {open && <PersonPicker disabled={add.isPending} onPick={(p) => add.mutate(p)} />}
          {add.isError && <p className="mt-2 text-[13px] text-danger">{t("deal.addFailed")}</p>}
          <div className="mt-4 flex justify-end">
            <Dialog.Close asChild><Button variant="secondary" size="sm">{t("common.cancel")}</Button></Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
