import { useEffect, useMemo, useRef, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import { CalendarDays, Check, ChevronDown, ExternalLink, MapPin, Pencil, Plus, Search, Ticket, UserPlus, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { downloads, fetchEventGuests, fetchLeads, setEventCapacity, setGuestStatus } from "@/lib/api";
import { DownloadButton } from "@/components/DownloadButton";
import { formatPhone, initials, profileLine, relativeTime } from "@/lib/format";
import { locale, tr, useT, type Key } from "@/lib/i18n";
import { useDebounced } from "@/lib/useDebounced";
import { DESKTOP, useMediaQuery } from "@/lib/useMediaQuery";
import { NewLeadDialog } from "@/features/leads/NewLeadDialog";
import type { EventGuest, EventGuests as Data, GuestStatus } from "@/lib/types";

const KEY = ["event", "guests"];
const CDMX = "America/Mexico_City";

// Статусы гостя по порядку; места занимают «придёт», «оплатил», «пришёл».
export const GUEST_STATUSES: GuestStatus[] = ["paid", "going", "maybe", "invited", "attended", "declined"];
const LABEL: Record<GuestStatus, Key> = {
  invited: "guest.invited", maybe: "guest.maybe", going: "guest.going",
  paid: "guest.paid", attended: "guest.attended", declined: "guest.declined",
};
const TONE: Record<GuestStatus, string> = {
  paid: "bg-success-bg text-success",
  going: "bg-info-bg text-info",
  maybe: "bg-accent-bg text-accent-ink",
  invited: "bg-neutral-bg text-neutral",
  attended: "bg-primary/10 text-primary",
  declined: "bg-elevated text-muted",
};
const DOT: Record<GuestStatus, string> = {
  paid: "bg-success", going: "bg-info", maybe: "bg-accent-ink", invited: "bg-neutral", attended: "bg-primary", declined: "bg-muted",
};
export const guestLabel = (s: GuestStatus) => tr(LABEL[s]);
// «6000» → «6,000» (в настройках цену пишут как попало: 6000, 6,000, 6 000)
const money = (v: string) => (/^\d+$/.test(v.trim()) ? Number(v.trim()).toLocaleString("en-US") : v);

function eventDay(date: string): string {
  if (!date) return "";
  const d = new Date(`${date}T12:00:00`);
  const s = d.toLocaleDateString(locale(), { weekday: "long", day: "numeric", month: "long", timeZone: CDMX });
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function daysLeft(date: string): number | null {
  if (!date) return null;
  const today = new Date().toLocaleDateString("en-CA", { timeZone: CDMX });
  return Math.round((Date.parse(`${date}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86_400_000);
}

// «Кто идёт»: карточка ивента с местами, счётчики по статусам (они же фильтр), список гостей.
export function EventGuests({ onOpenLead, onSettings }: { onOpenLead: (phone: string) => void; onSettings: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const desktop = useMediaQuery(DESKTOP);
  const { data, isPending, isError, refetch } = useQuery({ queryKey: KEY, queryFn: fetchEventGuests, refetchInterval: 30_000 });
  const [filter, setFilter] = useState<GuestStatus | "all">("all");
  const [adding, setAdding] = useState(false);

  const change = useMutation({
    mutationFn: (v: { phone: string; status: GuestStatus | null }) => setGuestStatus(v.phone, v.status),
    onMutate: async (v) => {
      await qc.cancelQueries({ queryKey: KEY });
      const prev = qc.getQueryData<Data>(KEY);
      if (prev) qc.setQueryData<Data>(KEY, recount({
        ...prev,
        guests: v.status ? prev.guests.map((g) => (g.phone === v.phone ? { ...g, status: v.status! } : g))
                         : prev.guests.filter((g) => g.phone !== v.phone),
      }));
      return { prev };
    },
    onError: (_e, _v, ctx) => { if (ctx?.prev) qc.setQueryData(KEY, ctx.prev); },
    onSettled: () => qc.invalidateQueries({ queryKey: KEY }),
  });

  const guests = useMemo(() => {
    const list = data?.guests ?? [];
    const order = (s: GuestStatus) => GUEST_STATUSES.indexOf(s);
    return [...list].filter((g) => filter === "all" || g.status === filter)
      .sort((a, b) => order(a.status) - order(b.status));
  }, [data, filter]);

  if (isPending) return <div className="mt-4 space-y-3"><Skeleton className="h-40 w-full rounded-card" /><Skeleton className="h-64 w-full rounded-card" /></div>;
  if (isError || !data) return <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />;

  const ev = data.event;
  if (!ev.date) {
    return <EmptyState icon={<CalendarDays size={26} />} title={t("guest.noEvent")}
                       action={<Button size="sm" onClick={onSettings}>{t("guest.setDate")}</Button>} />;
  }
  const left = daysLeft(ev.date);
  const total = data.guests.length;
  const checkInDay = left != null && left <= 0 && left >= -2;

  return (
    <div className="mt-4 space-y-4">
      <EventCard data={data} left={left} />

      <div className="flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label={t("guest.filter")}>
          <Pill on={filter === "all"} onClick={() => setFilter("all")} label={t("common.all")} n={total} />
          {GUEST_STATUSES.map((s) => (data.counts[s] > 0 || filter === s) && (
            <Pill key={s} on={filter === s} onClick={() => setFilter(s)} label={guestLabel(s)} n={data.counts[s]} dot={DOT[s]} />
          ))}
        </div>
        <span className="ml-auto flex gap-2">
          {total > 0 && <DownloadButton onDownload={downloads.guests} compact={!desktop} />}
          <Button size="sm" icon={<UserPlus size={16} />} onClick={() => setAdding(true)}>{t("guest.add")}</Button>
        </span>
      </div>

      {total === 0 ? (
        <div className="rounded-card border border-dashed border-line px-6 py-10 text-center">
          <Ticket size={26} className="mx-auto text-muted" />
          <p className="mt-3 text-[15px] font-medium text-ink">{t("guest.emptyTitle")}</p>
          <p className="mt-1 text-[14px] text-muted">{t("guest.emptyText")}</p>
          <Button size="sm" className="mt-4" icon={<UserPlus size={16} />} onClick={() => setAdding(true)}>{t("guest.add")}</Button>
        </div>
      ) : desktop ? (
        <table className="w-full border-separate border-spacing-0 overflow-hidden rounded-card border border-line bg-surface text-[14px]">
          <thead>
            <tr className="[&>th]:border-b [&>th]:border-line [&>th]:bg-elevated/50 [&>th]:px-3 [&>th]:py-2 [&>th]:text-left [&>th]:text-[12px] [&>th]:font-semibold [&>th]:text-muted">
              <th className="!pl-4">{t("table.name")}</th><th>{t("guest.contact")}</th><th>{t("guest.status")}</th>
              <th>{t("guest.added")}</th><th className="!pr-4">{t("nl.note")}</th>
            </tr>
          </thead>
          <tbody>
            {guests.map((g) => (
              <tr key={g.phone} onClick={() => onOpenLead(g.phone)}
                  className="cursor-pointer hover:bg-elevated/60 [&>td]:border-b [&>td]:border-line [&>td]:px-3 [&>td]:py-2 [&:last-child>td]:border-b-0">
                <td className="!pl-4"><GuestName g={g} /></td>
                <td className="whitespace-nowrap text-[13px] text-muted">{g.telegram ? `@${g.telegram}` : formatPhone(g.phone)}</td>
                <td onClick={(e) => e.stopPropagation()}>
                  <span className="flex items-center gap-2">
                    <StatusMenu value={g.status} onChange={(s) => change.mutate({ phone: g.phone, status: s })} />
                    {checkInDay && <CheckIn g={g} onCheck={() => change.mutate({ phone: g.phone, status: "attended" })} />}
                  </span>
                </td>
                <td className="whitespace-nowrap text-[13px] text-muted">{[g.by, g.at ? relativeTime(g.at) : null].filter(Boolean).join(", ")}</td>
                <td className="!pr-4 max-w-[220px] truncate text-[13px] text-muted">{g.note}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <ul className="divide-y divide-line rounded-card border border-line bg-surface">
          {guests.map((g) => (
            <li key={g.phone} className="flex items-center gap-2 px-3 py-2.5">
              <button onClick={() => onOpenLead(g.phone)} className="min-w-0 flex-1 text-left"><GuestName g={g} /></button>
              {checkInDay && <CheckIn g={g} onCheck={() => change.mutate({ phone: g.phone, status: "attended" })} />}
              <StatusMenu value={g.status} onChange={(s) => change.mutate({ phone: g.phone, status: s })} />
            </li>
          ))}
        </ul>
      )}

      {adding && <AddGuestDialog onClose={() => setAdding(false)} existing={new Set(data.guests.map((g) => g.phone))}
                                 onAdd={(phone, status) => change.mutate({ phone, status })} />}
    </div>
  );
}

function recount(d: Data): Data {
  const counts = { invited: 0, maybe: 0, going: 0, paid: 0, attended: 0, declined: 0 } as Data["counts"];
  d.guests.forEach((g) => { counts[g.status] += 1; });
  return { ...d, counts, taken: counts.going + counts.paid + counts.attended };
}

function EventCard({ data, left }: { data: Data; left: number | null }) {
  const t = useT();
  const qc = useQueryClient();
  const ev = data.event;
  const [editCap, setEditCap] = useState(false);
  const [cap, setCap] = useState(ev.capacity ? String(ev.capacity) : "");
  const saveCap = useMutation({
    mutationFn: (n: number | null) => setEventCapacity(n),
    onSuccess: () => { setEditCap(false); qc.invalidateQueries({ queryKey: KEY }); },
  });
  const pct = ev.capacity ? Math.min(100, Math.round((data.taken / ev.capacity) * 100)) : 0;
  const when = [ev.start, ev.end].filter(Boolean).join("–");

  return (
    <section className="overflow-hidden rounded-card border border-line bg-surface">
      <div className="flex gap-4 p-4">
        {ev.image ? (
          <img src={ev.image} alt="" className="h-28 w-28 shrink-0 rounded-[10px] object-cover sm:h-32 sm:w-32" />
        ) : (
          <div className="grid h-28 w-28 shrink-0 place-items-center rounded-[10px] bg-primary/10 text-primary sm:h-32 sm:w-32">
            <span className="text-center leading-none">
              <span className="block font-display text-[34px] font-semibold tabnums">{ev.date.slice(8, 10)}</span>
              <span className="mt-1 block text-[12px] font-semibold uppercase tracking-wide">
                {new Date(`${ev.date}T12:00:00`).toLocaleDateString(locale(), { month: "short", timeZone: CDMX }).replace(".", "")}
              </span>
            </span>
          </div>
        )}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <h2 className="font-display text-[19px] font-semibold leading-tight text-ink">{eventDay(ev.date)}</h2>
            {left != null && left >= 0 && (
              <span className="text-[13px] font-medium text-primary">
                {left === 0 ? t("time.today") : left === 1 ? t("time.tomorrow") : t("guest.inDays", { n: left })}
              </span>
            )}
            {left != null && left < 0 && <span className="text-[13px] font-medium text-muted">{t("guest.past")}</span>}
          </div>
          <ul className="mt-2 space-y-1 text-[14px] text-ink">
            {when && <li className="flex items-center gap-2"><CalendarDays size={15} className="shrink-0 text-muted" />{when}</li>}
            {ev.address && <li className="flex items-center gap-2"><MapPin size={15} className="shrink-0 text-muted" /><span className="truncate">{ev.address}</span></li>}
            {ev.price && (
              <li className="flex items-center gap-2"><Ticket size={15} className="shrink-0 text-muted" />
                <span className="font-medium">{t("money.mxn", { n: money(ev.price) })}</span>
                {ev.priceOld && <span className="text-muted line-through">{t("money.mxn", { n: money(ev.priceOld) })}</span>}
              </li>
            )}
          </ul>
          {ev.link && (
            <a href={ev.link} target="_blank" rel="noreferrer" className="mt-2 inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline">
              {t("guest.page")} <ExternalLink size={13} />
            </a>
          )}
        </div>
      </div>

      {/* места: занято из N. Мест не всегда 30 — число задаёт команда, можно не задавать */}
      <div className="border-t border-line px-4 py-3">
        <div className="flex items-baseline gap-2">
          <span className="font-display text-[22px] font-semibold text-ink tabnums">{data.taken}</span>
          {editCap ? (
            <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); const n = parseInt(cap, 10); saveCap.mutate(n > 0 ? n : null); }}>
              <span className="text-[14px] text-muted">{t("guest.of")}</span>
              <input autoFocus value={cap} onChange={(e) => setCap(e.target.value.replace(/\D/g, "").slice(0, 4))} inputMode="numeric"
                     className="h-8 w-20 rounded-control border border-line bg-paper px-2 text-[14px] outline-none focus:border-primary/60" placeholder="30" />
              <Button size="sm" type="submit" disabled={saveCap.isPending}><Check size={15} /></Button>
              <Button size="sm" variant="ghost" type="button" onClick={() => setEditCap(false)}><X size={15} /></Button>
            </form>
          ) : ev.capacity ? (
            <button onClick={() => setEditCap(true)} className="group inline-flex items-center gap-1 text-[14px] text-muted hover:text-ink">
              {t("guest.ofSeats", { n: ev.capacity })}<Pencil size={12} className="opacity-0 group-hover:opacity-100" />
            </button>
          ) : (
            <span className="text-[14px] text-muted">
              {t("guest.goingCount")}
              <button onClick={() => setEditCap(true)} className="ml-3 font-medium text-primary hover:underline">{t("guest.setSeats")}</button>
            </span>
          )}
          {ev.capacity ? (
            <span className={cn("ml-auto text-[13px] font-medium", data.taken >= ev.capacity ? "text-danger" : "text-muted")}>
              {data.taken >= ev.capacity ? t("guest.full") : t("guest.left", { n: ev.capacity - data.taken })}
            </span>
          ) : null}
        </div>
        {ev.capacity ? (
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-elevated" role="progressbar" aria-valuenow={data.taken} aria-valuemax={ev.capacity}>
            <div className={cn("h-full rounded-full transition-[width] duration-300", data.taken >= ev.capacity ? "bg-danger" : "bg-primary")} style={{ width: `${pct}%` }} />
          </div>
        ) : null}
      </div>
    </section>
  );
}

function Pill({ on, onClick, label, n, dot }: { on: boolean; onClick: () => void; label: string; n: number; dot?: string }) {
  return (
    <button role="tab" aria-selected={on} onClick={onClick}
            className={cn("inline-flex h-8 items-center gap-1.5 rounded-control border px-3 text-[13px] font-medium transition-colors duration-150 ease-standard",
                          on ? "border-ink bg-ink text-paper" : "border-line bg-surface text-ink hover:border-ink/40")}>
      {dot && <span className={cn("h-2 w-2 rounded-full", dot)} />}
      {label}<span className={cn("tabnums", on ? "text-paper/70" : "text-muted")}>{n}</span>
    </button>
  );
}

// В день ивента (и после) — отметить, что гость пришёл, одной кнопкой (как check-in в Partiful)
function CheckIn({ g, onCheck }: { g: EventGuest; onCheck: () => void }) {
  const t = useT();
  if (g.status === "attended" || g.status === "declined") return null;
  return (
    <button onClick={(e) => { e.stopPropagation(); onCheck(); }}
            className="inline-flex h-7 items-center gap-1 rounded-control border border-line px-2.5 text-[12px] font-semibold text-ink hover:border-primary hover:text-primary">
      <Check size={13} /> {t("guest.checkIn")}
    </button>
  );
}

function GuestName({ g }: { g: EventGuest }) {
  const t = useT();
  return (
    <span className="flex min-w-0 items-center gap-3">
      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-elevated text-[12px] font-semibold text-muted">{initials(g.name, g.phone)}</span>
      <span className="min-w-0">
        <span className="block truncate font-medium text-ink">{g.name || t("common.noName")}</span>
        <span className="block truncate text-[12px] text-muted">{profileLine(g) || formatPhone(g.phone)}</span>
      </span>
    </span>
  );
}

// Статус гостя — кнопкой-бейджем, по клику список. Меню position:fixed: таблица со скруглением
// обрезает (overflow-hidden) всё, что вылезает за её край.
function StatusMenu({ value, onChange }: { value: GuestStatus; onChange: (s: GuestStatus | null) => void }) {
  const t = useT();
  const [pos, setPos] = useState<{ top: number; right: number } | null>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!pos) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !(menu.current?.contains(e.target as Node) || btn.current?.contains(e.target as Node))) setPos(null);
    };
    const off = () => setPos(null);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    window.addEventListener("scroll", off, true);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", close); window.removeEventListener("scroll", off, true); };
  }, [pos]);
  const toggle = () => {
    if (pos) { setPos(null); return; }
    const r = btn.current!.getBoundingClientRect();
    const h = 7 * 36 + 16;
    setPos({ top: r.bottom + h + 8 > window.innerHeight ? Math.max(8, r.top - h - 4) : r.bottom + 4, right: window.innerWidth - r.right });
  };
  const pick = (s: GuestStatus | null) => { setPos(null); onChange(s); };
  const item = "flex h-9 w-full items-center gap-2 rounded-control px-2.5 text-left text-[14px] text-ink hover:bg-elevated";
  return (
    <>
      <button ref={btn} onClick={toggle} aria-haspopup="menu" aria-expanded={!!pos}
              className={cn("inline-flex h-7 items-center gap-1 rounded-md px-2.5 text-[12px] font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40", TONE[value])}>
        {guestLabel(value)}<ChevronDown size={13} className="opacity-70" />
      </button>
      {pos && (
        <div ref={menu} role="menu" style={{ position: "fixed", top: pos.top, right: pos.right }}
             className="z-50 w-48 rounded-card border border-line bg-surface p-1 shadow-lift">
          {GUEST_STATUSES.map((s) => (
            <button key={s} role="menuitemradio" aria-checked={s === value} onClick={() => pick(s)} className={item}>
              <span className={cn("h-2 w-2 rounded-full", DOT[s])} />
              <span className="flex-1">{guestLabel(s)}</span>
              {s === value && <Check size={14} className="text-primary" />}
            </button>
          ))}
          <div className="my-1 h-px bg-line" />
          <button role="menuitem" onClick={() => pick(null)} className={cn(item, "text-danger hover:bg-danger-bg")}>{t("guest.remove")}</button>
        </div>
      )}
    </>
  );
}

// «+ Гость»: найти лида по имени/телефону и выбрать статус; нет в базе — завести нового тут же.
function AddGuestDialog({ onClose, onAdd, existing }: {
  onClose: () => void; onAdd: (phone: string, status: GuestStatus) => void; existing: Set<string>;
}) {
  const t = useT();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<GuestStatus>("going");
  const [creating, setCreating] = useState(false);
  const dq = useDebounced(q.trim(), 200);
  const res = useQuery({
    queryKey: ["leads", "guest-search", dq], queryFn: () => fetchLeads({ search: dq, limit: 8, clients: true }),
    enabled: dq.length >= 2, placeholderData: keepPreviousData,
  });
  const found = dq.length >= 2 ? res.data?.leads ?? [] : [];
  const pick = (phone: string) => { onAdd(phone, status); onClose(); };

  if (creating) {
    return <NewLeadDialog open onOpenChange={(o) => !o && onClose()} defaults={{ name: /\d{6,}/.test(q) ? undefined : q.trim(), phone: /\d{6,}/.test(q) ? q.trim() : undefined, cameFrom: "event", interest: "event" }}
                          onPick={pick} />;
  }
  return (
    <Dialog.Root open onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <Dialog.Content className="fixed left-1/2 top-[12vh] z-50 w-[min(94vw,30rem)] -translate-x-1/2 rounded-card border border-line bg-surface shadow-lift focus:outline-none">
          <div className="flex items-center justify-between px-5 pt-4">
            <Dialog.Title className="font-display text-lg font-semibold text-ink">{t("guest.addTitle")}</Dialog.Title>
            <Dialog.Close aria-label={t("common.close")} className="grid h-8 w-8 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink"><X size={18} /></Dialog.Close>
          </div>
          <div className="px-5 pt-3">
            <div className="flex flex-wrap gap-1.5">
              {(["going", "paid", "maybe", "invited"] as GuestStatus[]).map((s) => (
                <button key={s} type="button" aria-pressed={status === s} onClick={() => setStatus(s)}
                        className={cn("h-8 rounded-control border px-3 text-[13px] font-medium", status === s ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
                  {guestLabel(s)}
                </button>
              ))}
            </div>
            <div className="mt-3 flex h-10 items-center gap-2 rounded-control border border-line bg-paper px-3 focus-within:border-primary/60 focus-within:ring-2 focus-within:ring-primary/20">
              <Search size={16} className="text-muted" />
              <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("common.nameOrPhone")}
                     className="min-w-0 flex-1 bg-transparent text-[15px] text-ink outline-none placeholder:text-muted" />
            </div>
          </div>
          <ul className="mt-2 max-h-[46vh] overflow-y-auto px-2">
            {found.map((l) => {
              const already = existing.has(l.phone);
              return (
                <li key={l.phone}>
                  <button disabled={already} onClick={() => pick(l.phone)}
                          className="flex w-full items-center gap-3 rounded-control px-3 py-2 text-left hover:bg-elevated disabled:opacity-50">
                    <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-elevated text-[12px] font-semibold text-muted">{initials(l.name || l.whatsappName, l.phone)}</span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[14px] font-medium text-ink">{l.name || l.whatsappName || t("common.noName")}</span>
                      <span className="block truncate text-[12px] text-muted">{[formatPhone(l.phone), profileLine(l)].filter(Boolean).join(", ")}</span>
                    </span>
                    {already ? <span className="text-[12px] text-muted">{t("guest.already")}</span> : <Plus size={16} className="text-muted" />}
                  </button>
                </li>
              );
            })}
            {dq.length >= 2 && !res.isFetching && found.length === 0 && (
              <li className="px-3 py-2 text-[14px] text-muted">{t("common.nobodyFound")}</li>
            )}
          </ul>
          <div className="border-t border-line px-5 py-3">
            <button onClick={() => setCreating(true)} className="inline-flex items-center gap-2 text-[14px] font-medium text-primary hover:underline">
              <UserPlus size={16} /> {t("guest.newPerson")}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
