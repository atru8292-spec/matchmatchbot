import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, Pencil, X } from "lucide-react";
import { fetchLinks, patchLeadFields, type LeadFieldsPatch } from "@/lib/api";
import { cn } from "@/lib/cn";
import { isTelegramLead } from "@/lib/format";
import { VERDICT, isRejectedPhoto } from "@/lib/photoVerdict";
import { locale, useT, type Key } from "@/lib/i18n";
import type { CallSummary, LeadDetail, LeadPhoto, TimelineItem } from "@/lib/types";

// Код интереса (значение поля на сервере) → ключ подписи.
const INTEREST_KEY: Record<string, Key> = { event: "interest.event", agency: "interest.agency", both: "interest.both" };

function Row({ label, value, tone = "text-ink" }: { label: string; value: string | null | undefined; tone?: string }) {
  if (!value) return null;
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5">
      <dt className="shrink-0 text-[14px] text-muted">{label}</dt>
      <dd className={cn("min-w-0 break-words text-right text-[14px] font-medium", tone)}>{value}</dd>
    </div>
  );
}

type FieldKey = "age" | "profession" | "city" | "maritalStatus" | "interest" | "source";

// Поле анкеты с правкой на месте: нажать, поменять, Enter (Esc отменяет). Пустое тоже можно заполнить.
// Клетка сетки в две колонки: подпись сверху, значение снизу (2026-11-27: анкета строками была длинной,
// и созвон, сделки и задачи уезжали вниз за край).
function EditField({ lead, label, field, value, display, options }: {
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
      <div className="col-span-2 py-1">
        <dt className="text-[12px] text-muted">{label}</dt>
        <dd className="mt-0.5 flex min-w-0 items-center gap-1">
          {options ? (
            <select autoFocus value={v} onChange={(e) => setV(e.target.value)}
                    className="h-8 min-w-0 flex-1 rounded-control border border-primary/60 bg-paper px-2 text-[14px] outline-none">
              <option value="">{t("prof.notSet")}</option>
              {options.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
          ) : (
            <input autoFocus value={v} onChange={(e) => setV(e.target.value)} inputMode={field === "age" ? "numeric" : "text"}
                   onKeyDown={(e) => { if (e.key === "Enter") save(); if (e.key === "Escape") { setEdit(false); setV(value); } }}
                   className="h-8 min-w-0 flex-1 rounded-control border border-primary/60 bg-paper px-2 text-[14px] outline-none" />
          )}
          <button onClick={save} disabled={m.isPending} aria-label={t("common.save")} className="grid h-8 w-8 place-items-center rounded-control text-primary hover:bg-elevated"><Check size={16} /></button>
          <button onClick={() => { setEdit(false); setV(value); }} aria-label={t("common.cancel")} className="grid h-8 w-8 place-items-center rounded-control text-muted hover:bg-elevated"><X size={16} /></button>
        </dd>
      </div>
    );
  }
  return (
    <button onClick={() => { setV(value); setEdit(true); }}
            className="group -mx-1.5 min-w-0 rounded-control px-1.5 py-1 text-left hover:bg-elevated/60">
      <dt className="flex items-center gap-1 text-[12px] text-muted">
        {label}<Pencil size={11} className="shrink-0 opacity-0 group-hover:opacity-100" />
      </dt>
      <dd className="break-words text-[14px] font-medium leading-snug text-ink">
        {display || value || <span className="font-normal text-muted">{t("prof.add")}</span>}
      </dd>
    </button>
  );
}

// Что с фото: одобрено, ждет одобрения Instagram, не подходит или еще не прислал (2026-11-27).
function photoStatus(lead: LeadDetail): { key: Key; tone: string } {
  const verdicts = lead.photos.map((p) => p.verdict);
  if (verdicts.includes("ok")) return { key: "prof.photoOk", tone: "text-success" };
  if (lead.photoReceived) return lead.photos.length
    ? { key: "prof.photoOk", tone: "text-success" } : { key: "prof.photoRedOk", tone: "text-success" };
  if (lead.redPendiente) return { key: "prof.photoRedWait", tone: "text-accent-ink" };
  if (!lead.photos.length) return { key: "prof.photoNone", tone: "text-muted" };
  const last = verdicts[verdicts.length - 1];
  if (last === "reject") return { key: "prof.photoReject", tone: "text-danger" };
  return { key: "prof.photoCheck", tone: "text-accent-ink" };
}

// Последний разобранный созвон: из него берем «О нем» и «Кого ищет».
function lastCallSummary(timeline: TimelineItem[]): { at: string; s: CallSummary } | null {
  const calls = timeline.filter((i): i is Extract<TimelineItem, { kind: "call" }> => i.kind === "call" && !!i.summary);
  if (!calls.length) return null;
  const c = calls.reduce((a, b) => (a.createdAt > b.createdAt ? a : b));
  return { at: c.createdAt, s: c.summary as CallSummary };
}

// «27 ноября» (без «Сегодня»: «с Сегодня» читается криво)
const dayMonth = (iso: string) => new Date(iso).toLocaleDateString(locale(), { day: "numeric", month: "long" });

function Bullets({ title, items }: { title: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <div className="pt-2">
      <p className="pb-0.5 text-[13px] text-muted">{title}</p>
      <ul className="list-disc space-y-0.5 pl-4 text-[14px] leading-snug text-ink marker:text-muted">
        {items.slice(0, 4).map((x, i) => <li key={i}>{x}</li>)}
      </ul>
    </div>
  );
}

// Анкета в правой колонке (2026-11-27, по UX-ревью): возраст, профессию, город и семейное положение уже видно
// в шапке, поэтому здесь коротко: интерес, фото и чего еще не знаем. «Вся анкета» раскрывает поля с правкой
// и контакты. Так под анкетой сразу видно созвон, задачи и сделки, листать не нужно.
export function LeadAbout({ lead, defaultOpen = false }: { lead: LeadDetail; defaultOpen?: boolean }) {
  const t = useT();
  const [open, setOpen] = useState(defaultOpen);
  const [callOpen, setCallOpen] = useState(false);
  const interestOptions = Object.entries(INTEREST_KEY).map(([k, key]) => [k, t(key)] as [string, string]);
  const photo = photoStatus(lead);
  const call = lastCallSummary(lead.timeline);
  const about = call?.s.aboutHim ?? [];
  const looking = call?.s.lookingFor ?? [];
  const interest = lead.interest ? (INTEREST_KEY[lead.interest] ? t(INTEREST_KEY[lead.interest]) : lead.interest) : null;
  // откуда пришел: метка ссылки → название из раздела «Ссылки»; не из списка — сама метка
  const links = useQuery({ queryKey: ["links"], queryFn: fetchLinks, enabled: open, staleTime: 60_000 });
  const sourceOptions: [string, string][] = (links.data?.links ?? []).map((l) => [l.code, l.label]);
  if (lead.source && !sourceOptions.some(([c]) => c === lead.source)) sourceOptions.push([lead.source, lead.source]);
  const source = lead.source ? (sourceOptions.find(([c]) => c === lead.source)?.[1] ?? lead.source) : null;
  const missing = ([
    [!lead.maritalStatus, "prof.marital"], [!lead.age, "prof.age"], [!lead.profession, "prof.profession"], [!lead.city, "prof.city"],
  ] as [boolean, Key][]).filter(([m]) => m).map(([, k]) => t(k).toLowerCase());
  return (
    <section>
      <div className="flex items-center justify-between pb-1.5">
        <h2 className="text-[14px] font-semibold text-ink">{t("prof.title")}</h2>
        <button onClick={() => setOpen((o) => !o)} aria-expanded={open}
                className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline">
          {open ? t("prof.collapse") : t("prof.all")}
          <ChevronDown size={14} className={cn("transition-transform duration-150 ease-standard", open && "rotate-180")} />
        </button>
      </div>
      {open ? (
        <>
          <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5">
            <EditField lead={lead} label={t("prof.interest")} field="interest" value={lead.interest ?? ""} display={interest}
                       options={interestOptions} />
            <EditField lead={lead} label={t("prof.marital")} field="maritalStatus" value={lead.maritalStatus ?? ""} />
            <EditField lead={lead} label={t("prof.age")} field="age" value={lead.age ? String(lead.age) : ""} />
            <EditField lead={lead} label={t("prof.profession")} field="profession" value={lead.profession ?? ""} />
            <EditField lead={lead} label={t("prof.city")} field="city" value={lead.city ?? ""} />
            <EditField lead={lead} label={t("prof.source")} field="source" value={lead.source ?? ""} display={source}
                       options={sourceOptions} />
            <div className="min-w-0 py-1">
              <dt className="text-[12px] text-muted">{t("common.photos")}</dt>
              <dd className={cn("text-[14px] font-medium leading-snug", photo.tone)}>{t(photo.key)}</dd>
            </div>
          </dl>
          {lead.photos.length > 0 && <Photos photos={lead.photos} />}
          <LeadContacts lead={lead} />
        </>
      ) : (
        <>
          <dl className="grid grid-cols-2 gap-x-3">
            <div className="min-w-0">
              <dt className="text-[12px] text-muted">{t("prof.interest")}</dt>
              <dd className={cn("text-[14px] font-medium leading-snug", interest ? "text-ink" : "text-muted")}>{interest ?? t("prof.unknown")}</dd>
            </div>
            <div className="min-w-0">
              <dt className="text-[12px] text-muted">{t("common.photos")}</dt>
              <dd className={cn("text-[14px] font-medium leading-snug", photo.tone)}>{t(photo.key)}</dd>
            </div>
          </dl>
          {lead.photos.length > 0 && <Photos photos={lead.photos} />}
          {missing.length > 0 && (
            <button onClick={() => setOpen(true)} className="mt-1.5 block text-left text-[13px] text-muted hover:text-ink">
              {t("prof.missing", { list: missing.join(", ") })}
            </button>
          )}
        </>
      )}
      {call && (
        <div className="mt-2">
          <button onClick={() => setCallOpen((o) => !o)} aria-expanded={callOpen}
                  className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline">
            <ChevronDown size={14} className={cn("transition-transform duration-150 ease-standard", callOpen && "rotate-180")} />
            {t("prof.fromCall", { date: dayMonth(call.at) })}
          </button>
          {callOpen && (about.length || looking.length ? (
            <>
              <Bullets title={t("sum.aboutHim")} items={about} />
              <Bullets title={t("sum.lookingFor")} items={looking} />
            </>
          ) : (
            <p className="pt-1 text-[14px] leading-snug text-ink">{call.s.brief}</p>
          ))}
        </div>
      )}
    </section>
  );
}

// Контакты внутри «Вся анкета»: откуда пишет, Telegram, почта, «в списке клиентов».
// Телефон и кнопка «Написать» в шапке карточки.
function LeadContacts({ lead }: { lead: LeadDetail }) {
  const t = useT();
  const channel = isTelegramLead(lead.phone) ? "Telegram" : "WhatsApp";
  return (
    <dl className="mt-2 border-t border-line pt-1.5">
      <Row label={t("prof.channel")} value={lead.firstMessageAt ? t("prof.since", { channel, date: dayMonth(lead.firstMessageAt) }) : channel} />
      <Row label="Telegram" value={lead.telegramUsername ? `@${lead.telegramUsername}` : null} />
      <Row label="Email" value={lead.email} />
      {lead.isClient && <Row label={t("prof.client")} value={lead.clientReason || t("prof.clientDefault")} />}
    </dl>
  );
}

function Photos({ photos }: { photos: LeadPhoto[] }) {
  const t = useT();
  const [open, setOpen] = useState<LeadPhoto | null>(null);
  return (
    <>
      <div className="flex flex-wrap gap-1.5 pt-1.5">
        {photos.map((p, i) => {
          // «Одобрено» уже в строке «Фото»; подпись только у тех, что не подошли или ждут проверки
          const v = p.verdict && p.verdict !== "ok" && p.verdict !== "payment_ok" ? VERDICT[p.verdict] : undefined;
          return (
            <button key={p.url + i} onClick={() => setOpen(p)} className="group text-left focus-visible:outline-none">
              <div className="h-12 w-12 overflow-hidden rounded-control bg-elevated ring-primary/40 group-focus-visible:ring-2">
                <img src={p.url} alt="" loading="lazy"
                     className={cn("h-full w-full object-cover", isRejectedPhoto(p.verdict) && "opacity-40")} />
              </div>
              {v && <span className={cn("mt-1 inline-block rounded-md px-1.5 py-0.5 text-[11px] font-medium", v.cls)}>{t(v.labelKey)}</span>}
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
