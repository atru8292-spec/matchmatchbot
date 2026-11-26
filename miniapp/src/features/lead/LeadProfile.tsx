import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { cn } from "@/lib/cn";
import { callWhen, formatPhone, isTelegramLead } from "@/lib/format";
import { VERDICT } from "@/lib/photoVerdict";
import type { LeadDetail, LeadPhoto } from "@/lib/types";

const INTEREST_LABEL: Record<string, string> = { event: "Ивент", agency: "Подбор", both: "Ивент и подбор" };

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

// Анкета лида: только заполненное. Справа от переписки (компьютер) или вкладка «Анкета» (телефон).
export function LeadProfile({ lead }: { lead: LeadDetail }) {
  const callFuture = lead.videocallAt && new Date(lead.videocallAt).getTime() > Date.now() - 3_600_000;
  const phone = isTelegramLead(lead.phone) ? lead.contactPhone : formatPhone(lead.phone);
  return (
    <div className="divide-y divide-line">
      <Section title="Анкета">
        <dl>
          <Row label="Интерес" value={lead.interest ? INTEREST_LABEL[lead.interest] ?? lead.interest : null} />
          <Row label="Возраст" value={lead.age ? String(lead.age) : null} />
          <Row label="Профессия" value={lead.profession} />
          <Row label="Город" value={lead.city} />
          <Row label="Семейное положение" value={lead.maritalStatus} />
        </dl>
        {!lead.age && !lead.profession && !lead.city && !lead.maritalStatus && !lead.interest && (
          <p className="py-1.5 text-[14px] text-muted">Пока пусто</p>
        )}
      </Section>

      {callFuture && (
        <Section title="Созвон">
          <p className="text-[15px] font-medium text-ink">{callWhen(lead.videocallAt)}</p>
          {lead.videocallAssignee && <p className="text-[14px] text-muted">ведёт {lead.videocallAssignee}</p>}
        </Section>
      )}

      <Section title="Контакты">
        <dl>
          <Row label="Телефон" value={phone} />
          <Row label="Telegram" value={lead.telegramUsername ? `@${lead.telegramUsername}` : null} />
          <Row label="Email" value={lead.email} />
        </dl>
        {!phone && !lead.telegramUsername && !lead.email && <p className="py-1.5 text-[14px] text-muted">Нет</p>}
      </Section>

      <Section title={lead.photos.length ? `Фото · ${lead.photos.length}` : "Фото"}>
        {lead.photos.length ? <Photos photos={lead.photos} /> : <p className="py-1.5 text-[14px] text-muted">Нет</p>}
      </Section>

      {lead.isClient && (
        <Section title="Клиент">
          <p className="text-[14px] text-ink">{lead.clientReason || "в списке клиентов, бот ему не пишет"}</p>
        </Section>
      )}
    </div>
  );
}

function Photos({ photos }: { photos: LeadPhoto[] }) {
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
              {v && <span className={cn("mt-1 inline-block rounded-full px-1.5 py-0.5 text-[11px] font-medium", v.cls)}>{v.label}</span>}
            </button>
          );
        })}
      </div>
      <Dialog.Root open={open !== null} onOpenChange={(o) => !o && setOpen(null)}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/70" />
          <Dialog.Content className="fixed inset-4 z-50 flex items-center justify-center focus:outline-none">
            <Dialog.Title className="sr-only">Фото</Dialog.Title>
            {open && <img src={open.url} alt="" className="max-h-full max-w-full rounded-card object-contain" />}
            <Dialog.Close className="absolute right-0 top-0 grid h-10 w-10 place-items-center rounded-full bg-surface text-ink" aria-label="Закрыть">
              <X size={18} />
            </Dialog.Close>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
