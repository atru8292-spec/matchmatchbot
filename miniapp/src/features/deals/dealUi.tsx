import { useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Check, ChevronDown, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { tr, useT, type Key } from "@/lib/i18n";
import type { Deal, DealProduct, DealStatus, LostReason } from "@/lib/types";

// Сделки (план Риты, 2026-11-27): две воронки. У билета нет предложения и договора.
export const DEAL_STAGES: Record<DealProduct, DealStatus[]> = {
  agency: ["open", "proposal", "contract", "won", "lost", "deferred"],
  event: ["open", "proposal", "won", "lost", "deferred"],      // proposal — «был звонок, ждет оплаты» (2026-12-07)
};
export const LOST_REASONS: LostReason[] = ["price", "timing", "competitor", "not_interested", "no_response", "not_qualified", "other"];

export const productLabel = (p: DealProduct) => tr(`deal.p.${p}` as Key);
// у ивента свои названия этапов (Рита 2026-12-07): «Был звонок, ждет оплаты», «Купил билет», «Следующий ивент»
export const stageLabel = (s: DealStatus, p?: DealProduct) => tr((p === "event" ? `deal.se.${s}` : `deal.s.${s}`) as Key);
/** Что значит этап — одной строкой под названием (владелица: «что такое предложение — не поняла», 2026-11-27). */
export const stageHint = (s: DealStatus, p?: DealProduct) => tr((p === "event" ? `deal.he.${s}` : `deal.h.${s}`) as Key);
export const reasonLabel = (r: LostReason) => tr(`deal.r.${r}` as Key);

export const STAGE_TONE: Record<DealStatus, string> = {
  open: "bg-info-bg text-info",
  proposal: "bg-accent-bg text-accent-ink",
  contract: "bg-primary/10 text-primary",
  won: "bg-success-bg text-success",
  lost: "bg-neutral-bg text-neutral",
  deferred: "bg-elevated text-muted",
};

export const STAGE_DOT: Record<DealStatus, string> = {
  open: "bg-info", proposal: "bg-accent", contract: "bg-primary", won: "bg-success", lost: "bg-neutral", deferred: "bg-muted",
};

/** Суммы в разных валютах одной строкой: «$12,000, 24,000 песо» (доллары с песо не складываем).
 *  Где смешаны агентство и ивент, лучше показывать по отдельности (sumsByProduct). */
export function moneyLine(list: { currency: string; amount: number }[]): string {
  const by = new Map<string, number>();
  for (const m of list) by.set(m.currency || "", (by.get(m.currency || "") ?? 0) + m.amount);
  return [...by.entries()].filter(([, a]) => a).map(([c, a]) => money(a, c)).join(", ");
}

/** 10000, "USD" → «$10,000»; 6000, "MXN" → «6,000 песо». Агентство в долларах, ивент в песо;
 *  «$6,000 MXN» читалось как доллары (владелица, 2026-11-27). */
export function money(amount: number | null | undefined, currency: string | null | undefined): string {
  if (amount == null) return "";
  const n = Math.round(amount).toLocaleString("en-US");
  const c = (currency || "").toUpperCase();
  if (c === "MXN") return tr("money.mxn", { n });
  if (c === "USD" || !c) return "$" + n;
  return n + " " + c;
}

/** Валюта сделки; в старых строках бывает пусто — тогда по продукту. */
export const dealCurrency = (d: Pick<Deal, "currency" | "product">) => d.currency || (d.product === "event" ? "MXN" : "USD");

/** Суммы сделок по продуктам: [["agency", "$15,000"], ["event", "36,000 песо"]], пустые пропускаем. */
export function sumsByProduct(deals: Deal[]): [DealProduct, string][] {
  return (["agency", "event"] as DealProduct[])
    .map((p) => [p, moneyLine(deals.filter((d) => d.product === p && d.amount)
      .map((d) => ({ currency: dealCurrency(d), amount: d.amount! })))] as [DealProduct, string])
    .filter(([, s]) => s);
}

// Этап сделки бейджем, по клику — список этапов этой воронки (меню position:fixed — таблица/колонка не обрезает)
export function DealStageMenu({ deal, onPick }: { deal: Deal; onPick: (s: DealStatus) => void }) {
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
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
  const stages = DEAL_STAGES[deal.product];
  const toggle = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (pos) { setPos(null); return; }
    const r = btn.current!.getBoundingClientRect();
    const h = stages.length * 36 + 10;
    setPos({ top: r.bottom + h + 8 > window.innerHeight ? Math.max(8, r.top - h - 4) : r.bottom + 4, left: Math.min(r.left, window.innerWidth - 200) });
  };
  return (
    <>
      <button ref={btn} onClick={toggle} aria-haspopup="menu" aria-expanded={!!pos}
              className={cn("inline-flex h-7 items-center gap-1 rounded-md px-2.5 text-[12px] font-semibold", STAGE_TONE[deal.status])}>
        {stageLabel(deal.status, deal.product)}<ChevronDown size={13} className="opacity-70" />
      </button>
      {pos && (
        <div ref={menu} role="menu" style={{ position: "fixed", top: pos.top, left: pos.left }}
             className="z-50 w-48 rounded-card border border-line bg-surface p-1 shadow-lift">
          {stages.map((s) => (
            <button key={s} role="menuitemradio" aria-checked={s === deal.status}
                    onClick={(e) => { e.stopPropagation(); setPos(null); if (s !== deal.status) onPick(s); }}
                    className="flex h-9 w-full items-center gap-2 rounded-control px-2.5 text-left text-[14px] text-ink hover:bg-elevated">
              <span className={cn("h-2 w-2 rounded-full", STAGE_DOT[s])} />
              <span className="flex-1">{stageLabel(s, deal.product)}</span>
              {s === deal.status && <Check size={14} className="text-primary" />}
            </button>
          ))}
        </div>
      )}
    </>
  );
}

const inputCls = "h-10 w-full rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20";

// «Купил» — сумма договора и сколько уже оплачено; «Не купил» — причина из списка Риты.
export function CloseDealDialog({ deal, to, pending, onClose, onSave }: {
  deal: Deal; to: "won" | "lost"; pending?: boolean; onClose: () => void;
  onSave: (patch: { amount?: number | null; payment?: number; lostReason?: LostReason; notes?: string }) => void;
}) {
  const t = useT();
  const [amount, setAmount] = useState(deal.amount != null ? String(deal.amount) : "");
  const [paid, setPaid] = useState("");
  const [reason, setReason] = useState<LostReason | null>(null);
  const [note, setNote] = useState("");
  // «10,000» → 10000; пусто или без цифр — null (не ноль); пустое поле не отправляем — не стираем сумму/дату оплаты
  const num = (v: string) => { const c = v.replace(/[^\d.]/g, ""); const n = Number(c); return c && Number.isFinite(n) ? n : null; };
  const who = deal.lead.name || t("common.lead");
  return (
    <Dialog.Root open onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[min(92vw,26rem)] -translate-x-1/2 -translate-y-1/2 rounded-card border border-line bg-surface p-5 shadow-lift focus:outline-none">
          <div className="flex items-start justify-between gap-3">
            <Dialog.Title className="font-display text-lg font-semibold text-ink">
              {to === "won" ? t("deal.wonTitle", { name: who }) : t("deal.lostTitle", { name: who })}
            </Dialog.Title>
            <Dialog.Close aria-label={t("common.close")} className="grid h-8 w-8 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink"><X size={18} /></Dialog.Close>
          </div>
          <p className="mt-0.5 text-[13px] text-muted">{productLabel(deal.product)}</p>
          {to === "won" ? (
            <div className="mt-4 space-y-3">
              <label className="block">
                <span className="mb-1 block text-sm text-muted">{t("deal.amount", { cur: deal.currency || "" })}</span>
                <input autoFocus value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" className={inputCls} />
              </label>
              <label className="block">
                <span className="mb-1 block text-sm text-muted">{t("deal.paidNow", { cur: deal.currency || "" })}</span>
                <input value={paid} onChange={(e) => setPaid(e.target.value)} inputMode="decimal" className={inputCls} />
              </label>
            </div>
          ) : (
            <div className="mt-4">
              <span className="mb-1.5 block text-sm text-muted">{t("deal.why")}</span>
              <div className="flex flex-wrap gap-1.5">
                {LOST_REASONS.map((r) => (
                  <button key={r} type="button" aria-pressed={reason === r} onClick={() => setReason(r)}
                          className={cn("h-8 rounded-control border px-3 text-[13px]", reason === r ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
                    {reasonLabel(r)}
                  </button>
                ))}
              </div>
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("deal.notePh")} className={cn(inputCls, "mt-3")} />
            </div>
          )}
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
            <Button size="sm" disabled={pending}
                    onClick={() => onSave(to === "won"
                      ? {
                          ...(num(amount) != null && num(amount) !== deal.amount ? { amount: num(amount) } : {}),
                          ...(num(paid) ? { payment: num(paid)! } : {}),
                        }
                      : { lostReason: reason ?? "other", notes: note.trim() || undefined })}>
              {pending ? <Loader2 size={16} className="animate-spin" /> : t("common.save")}
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** Дата «ГГГГ-ММ-ДД» по часам устройства (у команды Мехико). */
export const todayISO = () => new Date().toLocaleDateString("sv-SE");

// «Внести оплату»: сколько пришло и когда. Частями — каждая оплата своей строкой, в отчет по месяцу даты.
export function PaymentDialog({ deal, pending, onClose, onSave }: {
  deal: Deal; pending?: boolean; onClose: () => void; onSave: (v: { amount: number; paidAt: string }) => void;
}) {
  const t = useT();
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(todayISO());
  const num = (v: string) => { const c = v.replace(/[^\d.]/g, ""); const n = Number(c); return c && Number.isFinite(n) && n > 0 ? n : null; };
  const cur = dealCurrency(deal);
  const left = deal.amount != null ? deal.amount - (deal.paidAmount ?? 0) : null;
  const who = deal.lead.name || t("common.lead");
  const ok = num(amount) != null && !!date && date <= todayISO();
  return (
    <Dialog.Root open onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[min(92vw,26rem)] -translate-x-1/2 -translate-y-1/2 rounded-card border border-line bg-surface p-5 shadow-lift focus:outline-none">
          <div className="flex items-start justify-between gap-3">
            <Dialog.Title className="font-display text-lg font-semibold text-ink">{t("deal.payTitle", { name: who })}</Dialog.Title>
            <Dialog.Close aria-label={t("common.close")} className="grid h-8 w-8 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink"><X size={18} /></Dialog.Close>
          </div>
          <p className="mt-0.5 text-[13px] text-muted">
            {productLabel(deal.product)}
            {left != null && left > 0 && <>{", "}{t("deal.payLeft", { left: money(left, cur) })}</>}
          </p>
          <form className="mt-4 space-y-3" onSubmit={(e) => { e.preventDefault(); if (ok) onSave({ amount: num(amount)!, paidAt: date }); }}>
            <label className="block">
              <span className="mb-1 block text-sm text-muted">{t("deal.payAmount", { cur: deal.currency || "" })}</span>
              <input autoFocus value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal"
                     placeholder={left != null && left > 0 ? String(left) : undefined} className={inputCls} />
            </label>
            <label className="block">
              <span className="mb-1 block text-sm text-muted">{t("deal.payDate")}</span>
              <input type="date" value={date} max={todayISO()} onChange={(e) => setDate(e.target.value)} className={inputCls} />
              <span className="mt-1 block text-[12px] text-muted">{t("deal.payHint")}</span>
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
              <Button type="submit" size="sm" disabled={pending || !ok}>
                {pending ? <Loader2 size={16} className="animate-spin" /> : t("common.save")}
              </Button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
