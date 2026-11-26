import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Pencil, X } from "lucide-react";
import { patchLeadFields, type LeadFieldsPatch } from "@/lib/api";
import { cn } from "@/lib/cn";
import { callWhen, formatPhone, isTelegramLead } from "@/lib/format";
import { VERDICT } from "@/lib/photoVerdict";
import { useT, type Key } from "@/lib/i18n";
import type { LeadDetail, LeadPhoto } from "@/lib/types";

// Код интереса (значение поля на сервере) → ключ подписи.
const INTEREST_KEY: Record<string, Key> = { event: "interest.event", agency: "interest.agency", both: "interest.both" };

function Row({ label, value }: { label: string; value: string | null | undefined }) {
  if (!value) return null;
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5">
      <dt className="shrink-0 text-[14px] text-muted">{label}</dt>
      <dd className="min-w-0 break-words text-right text-[14px] font-medium text-ink">{value}</dd>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="py-3 first:pt-0">
      <h2 className="pb-1 text-[13px] font-semibold text-muted">{title}</h2>
      {children}
    </section>
  );
}

type FieldKey = "age" | "profession" | "city" | "maritalStatus" | "interest";

// Поле анкеты с правкой на месте: нажать — поменять — Enter (Esc — отмена). Пустое — тоже можно заполнить.
function EditRow({ lead, label, field, value, display, options }: {
  lead: LeadDetail; label: string; field: FieldKey; value: string; display?: string | null;
  options?: [string, string][];
}) {
  const t = useT();
  const qc = useQueryClient();
  const [edit, setEdit] = useState(false);
  const [v, setV] = useState(value);
  const m = useMutation({
    mutationFn: (patch: LeadFieldsPatch) => patchLeadFields(lead.phone, patch),
    onSuccess: () => { setEdit(false); qc.invalidateQueries({ queryKey: ["lead", lead.phone] }); qc.invalidateQueries({ queryKey: ["leads"] }); },
  });
  const save = () => {
    const t = v.trim();
    if (t === value) { setEdit(false); return; }
    if (field === "age") {
      const n = t ? Number(t) : null;
      if (n !== null && (!Number.isInteger(n) || n < 18 || n > 99)) return;
      m.mutate({ age: n });
    } else {
      m.mutate({ [field]: t || null } as LeadFieldsPatch);
    }
  };
  if (edit) {
    return (
      <div className="flex items-center gap-2 py-1">
        <dt className="w-28 shrink-0 text-[14px] text-muted">{label}</dt>
        <dd className="flex min-w-0 flex-1 items-center gap-1">
          {options ? (
            <select autoFocus value={v} onChange={(e) => setV(e.target.value)}
                    className="h-8 min-w-0 flex-1 rounded-[8px] border border-primary/60 bg-paper px-2 text-[14px] outline-none">
              <option value="">{t("prof.notSet")}</option>
              {options.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
          ) : (
            <input autoFocus value={v} onChange={(e) => setV(e.target.value)} inputMode={field === "age" ? "numeric" : "text"}
                   onKeyDown={(e) => { if (e.key === "Enter") save(); if (e.key === "Escape") { setEdit(false); setV(value); } }}
                   className="h-8 min-w-0 flex-1 rounded-[8px] border border-primary/60 bg-paper px-2 text-[14px] outline-none" />
          )}
          <button onClick={save} disabled={m.isPending} aria-label={t("common.save")} className="grid h-8 w-8 place-items-center rounded-[8px] text-primary hover:bg-elevated"><Check size={16} /></button>
          <button onClick={() => { setEdit(false); setV(value); }} aria-label={t("common.cancel")} className="grid h-8 w-8 place-items-center rounded-[8px] text-muted hover:bg-elevated"><X size={16} /></button>
        </dd>
      </div>
    );
  }
  return (
    <button onClick={() => { setV(value); setEdit(true); }}
            className="group flex w-full items-baseline justify-between gap-4 rounded-[8px] py-1.5 text-left hover:bg-elevated/60">
      <dt className="shrink-0 text-[14px] text-muted">{label}</dt>
      <dd className="flex min-w-0 items-center gap-1.5 text-right text-[14px] font-medium text-ink">
        {display || value || <span className="font-normal text-muted">{t("prof.add")}</span>}
        <Pencil size={12} className="shrink-0 text-muted opacity-0 group-hover:opacity-100" />
      </dd>
    </button>
  );
}

// Анкета лида (поля правятся на месте), контакты, фото. Справа от переписки или во вкладке «О нём».
export function LeadProfile({ lead }: { lead: LeadDetail }) {
  const t = useT();
  const interestOptions = Object.entries(INTEREST_KEY).map(([k, key]) => [k, t(key)] as [string, string]);
  const callFuture = lead.videocallAt && new Date(lead.videocallAt).getTime() > Date.now() - 3_600_000;
  const phone = isTelegramLead(lead.phone) ? lead.contactPhone : formatPhone(lead.phone);
  return (
    <div className="divide-y divide-line">
      <Section title={t("prof.title")}>
        <dl>
          <EditRow lead={lead} label={t("prof.interest")} field="interest" value={lead.interest ?? ""}
                   display={lead.interest ? (INTEREST_KEY[lead.interest] ? t(INTEREST_KEY[lead.interest]) : lead.interest) : null}
                   options={interestOptions} />
          <EditRow lead={lead} label={t("prof.age")} field="age" value={lead.age ? String(lead.age) : ""} />
          <EditRow lead={lead} label={t("prof.profession")} field="profession" value={lead.profession ?? ""} />
          <EditRow lead={lead} label={t("prof.city")} field="city" value={lead.city ?? ""} />
          <EditRow lead={lead} label={t("prof.marital")} field="maritalStatus" value={lead.maritalStatus ?? ""} />
        </dl>
      </Section>

      {callFuture && (
        <Section title={t("common.call")}>
          <p className="text-[15px] font-medium text-ink">{callWhen(lead.videocallAt)}</p>
          {lead.videocallAssignee && <p className="text-[14px] text-muted">{t("common.handledBy", { name: lead.videocallAssignee })}</p>}
        </Section>
      )}

      <Section title={t("prof.contacts")}>
        <dl>
          <Row label={t("prof.phone")} value={phone} />
          <Row label="Telegram" value={lead.telegramUsername ? `@${lead.telegramUsername}` : null} />
          <Row label="Email" value={lead.email} />
        </dl>
        {!phone && !lead.telegramUsername && !lead.email && <p className="py-1.5 text-[14px] text-muted">{t("common.none")}</p>}
      </Section>

      <Section title={lead.photos.length ? t("prof.photosN", { n: lead.photos.length }) : t("common.photos")}>
        {lead.photos.length ? <Photos photos={lead.photos} /> : <p className="py-1.5 text-[14px] text-muted">{t("common.none")}</p>}
      </Section>

      {lead.isClient && (
        <Section title={t("prof.client")}>
          <p className="text-[14px] text-ink">{lead.clientReason || t("prof.clientDefault")}</p>
        </Section>
      )}
    </div>
  );
}

function Photos({ photos }: { photos: LeadPhoto[] }) {
  const t = useT();
  const [open, setOpen] = useState<LeadPhoto | null>(null);
  return (
    <>
      <div className="grid grid-cols-3 gap-2 pt-1">
        {photos.map((p, i) => {
          const v = p.verdict ? VERDICT[p.verdict] : undefined;
          return (
            <button key={p.url + i} onClick={() => setOpen(p)} className="group text-left focus-visible:outline-none">
              <div className="aspect-square overflow-hidden rounded-[10px] bg-elevated ring-primary/40 group-focus-visible:ring-2">
                <img src={p.url} alt="" loading="lazy" className="h-full w-full object-cover" />
              </div>
              {v && <span className={cn("mt-1 inline-block rounded-full px-1.5 py-0.5 text-[11px] font-medium", v.cls)}>{t(v.labelKey)}</span>}
            </button>
          );
        })}
      </div>
      <Dialog.Root open={open !== null} onOpenChange={(o) => !o && setOpen(null)}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/70" />
          <Dialog.Content className="fixed inset-4 z-50 flex items-center justify-center focus:outline-none">
            <Dialog.Title className="sr-only">{t("common.photos")}</Dialog.Title>
            {open && <img src={open.url} alt="" className="max-h-full max-w-full rounded-card object-contain" />}
            <Dialog.Close className="absolute right-0 top-0 grid h-10 w-10 place-items-center rounded-full bg-surface text-ink" aria-label={t("common.close")}>
              <X size={18} />
            </Dialog.Close>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
