import { useState, type FormEvent, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import { Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { cn } from "@/lib/cn";
import { createLead } from "@/lib/api";
import { useT, type Key } from "@/lib/i18n";
import type { CameFrom, NewLeadInput, NewLeadResult } from "@/lib/types";

const FROM: [CameFrom, Key][] = [
  ["instagram", "nl.fromInstagram"], ["referral", "nl.fromReferral"], ["event", "nl.fromEvent"],
  ["telegram", "nl.fromTelegram"], ["whatsapp", "nl.fromWhatsapp"], ["other", "nl.fromOther"],
];
const INTEREST: [NonNullable<NewLeadInput["interest"]>, Key][] = [
  ["agency", "nl.intAgency"], ["event", "nl.intEvent"], ["both", "nl.intBoth"],
];

// «+ Лид»: команда заводит человека сама (познакомились на ивенте, рекомендация, написал в инстаграм).
// Справа панелью, как «Create contact» в HubSpot. Номер уже есть — не дублируем, предлагаем открыть.
// onPick — вместо «открыть лида» вернуть номер вызывающему (добавление гостя ивента): и нового, и уже существующего.
export function NewLeadDialog({ open, onOpenChange, onOpenLead, onPick, defaults }: {
  open: boolean; onOpenChange: (o: boolean) => void; onOpenLead?: (phone: string) => void;
  onPick?: (phone: string) => void; defaults?: Partial<NewLeadInput>;
}) {
  const t = useT();
  const qc = useQueryClient();
  const [phone, setPhone] = useState(defaults?.phone ?? "");
  const [name, setName] = useState(defaults?.name ?? "");
  const [telegram, setTelegram] = useState("");
  const [cameFrom, setCameFrom] = useState<CameFrom | undefined>(defaults?.cameFrom);
  const [interest, setInterest] = useState<NewLeadInput["interest"]>(defaults?.interest);
  const [note, setNote] = useState("");
  const [dup, setDup] = useState<NewLeadResult | null>(null);

  const reset = () => { setPhone(""); setName(""); setTelegram(""); setCameFrom(defaults?.cameFrom); setInterest(defaults?.interest); setNote(""); setDup(null); };
  const close = () => { onOpenChange(false); reset(); };

  const m = useMutation({
    mutationFn: () => createLead({
      phone: phone.trim(), name: name.trim() || undefined, telegram: telegram.trim() || undefined,
      cameFrom, interest, note: note.trim() || undefined,
    }),
    onSuccess: (r) => {
      if (r.existed) { setDup(r); return; }
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["pipeline"] });
      close();
      (onPick ?? onOpenLead)?.(r.phone);
    },
  });

  const digits = phone.replace(/\D/g, "").length;
  const canSave = digits >= 8 && !m.isPending;
  const submit = (e: FormEvent) => { e.preventDefault(); if (canSave) m.mutate(); };

  return (
    <Dialog.Root open={open} onOpenChange={(o) => (o ? onOpenChange(true) : close())}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/30" />
        <Dialog.Content
          className="fixed inset-y-0 right-0 z-50 flex w-full max-w-[440px] flex-col border-l border-line bg-surface shadow-lift focus:outline-none">
          <header className="flex items-center justify-between border-b border-line px-5 py-4">
            <Dialog.Title className="font-display text-lg font-semibold text-ink">{t("nl.title")}</Dialog.Title>
            <Dialog.Close className="grid h-9 w-9 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink" aria-label={t("common.close")}>
              <X size={18} />
            </Dialog.Close>
          </header>
          <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
              <Field label={t("nl.phone")} required hint={t("nl.phoneHint")}>
                <Input autoFocus value={phone} onChange={(e) => { setPhone(e.target.value); setDup(null); }}
                       inputMode="tel" placeholder="55 1234 5678" />
              </Field>
              {dup && (
                <div className="rounded-control border border-accent-ink/30 bg-accent-bg px-3 py-2.5 text-[14px] text-ink">
                  {t("nl.exists", { name: dup.name || t("common.noName") })}
                  <button type="button" onClick={() => { close(); (onPick ?? onOpenLead)?.(dup.phone); }}
                          className="ml-2 font-semibold text-primary hover:underline">{onPick ? t("nl.pickExisting") : t("nl.openExisting")}</button>
                </div>
              )}
              <Field label={t("nl.name")}>
                <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Carlos Mendoza" />
              </Field>
              <Field label={t("nl.telegram")}>
                <Input value={telegram} onChange={(e) => setTelegram(e.target.value)} placeholder="@carlos_mx" />
              </Field>
              <Field label={t("nl.cameFrom")} group>
                <Chips items={FROM} value={cameFrom} onChange={setCameFrom} />
              </Field>
              <Field label={t("nl.interest")} group>
                <Chips items={INTEREST} value={interest} onChange={setInterest} />
              </Field>
              <Field label={t("nl.note")}>
                <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3}
                          className="w-full resize-none rounded-control border border-line bg-surface px-3 py-2.5 text-[15px] text-ink outline-none placeholder:text-muted focus:border-primary/60 focus:ring-2 focus:ring-primary/20"
                          placeholder={t("nl.notePh")} />
              </Field>
              {m.isError && <p role="alert" className="text-[14px] text-danger">{(m.error as Error)?.message || t("api.error")}</p>}
            </div>
            <footer className="flex justify-end gap-2 border-t border-line px-5 py-3">
              <Button type="button" variant="secondary" onClick={close}>{t("common.cancel")}</Button>
              <Button type="submit" disabled={!canSave}>
                {m.isPending ? <Loader2 size={16} className="animate-spin" /> : t("nl.create")}
              </Button>
            </footer>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

// group — для кнопок-вариантов: не <label> (клик по подписи нажал бы первую кнопку)
function Field({ label, required, hint, group, children }: {
  label: string; required?: boolean; hint?: string; group?: boolean; children: ReactNode;
}) {
  const Tag = group ? "div" : "label";
  return (
    <Tag className="block" {...(group ? { role: "group", "aria-label": label } : {})}>
      <span className="mb-1.5 block text-[13px] font-medium text-muted">
        {label}{required && <span className="text-danger"> *</span>}
      </span>
      {children}
      {hint && <span className="mt-1 block text-[12px] text-muted">{hint}</span>}
    </Tag>
  );
}

function Chips<V extends string>({ items, value, onChange }: { items: [V, Key][]; value: V | undefined; onChange: (v: V | undefined) => void }) {
  const t = useT();
  return (
    <div className="flex flex-wrap gap-1.5">
      {items.map(([v, k]) => (
        <button key={v} type="button" aria-pressed={value === v} onClick={() => onChange(value === v ? undefined : v)}
                className={cn("h-8 rounded-control border px-3 text-[13px] font-medium transition-colors duration-150 ease-standard",
                              value === v ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
          {t(k)}
        </button>
      ))}
    </div>
  );
}
