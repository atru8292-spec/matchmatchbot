import { useEffect, useRef, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { CircleHelp, CircleUserRound, Plus, Search, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { StageBadge } from "@/components/ui/StageBadge";
import { cn } from "@/lib/cn";
import { fetchLeads } from "@/lib/api";
import { formatPhone, initials, profileLine } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { useDebounced } from "@/lib/useDebounced";
import { useMediaQuery } from "@/lib/useMediaQuery";
import { openTour } from "@/features/tour/Tour";
import { LangSwitch } from "./LangSwitch";

interface Props {
  onOpenLead: (phone: string) => void;
  onNewLead: () => void;
  onAccount?: () => void;
  userName?: string | null;
  className?: string;
  hideSearch?: boolean;
  hideNew?: boolean;      // «Лиды» и «Задачи»: у экрана своя кнопка, вторая «+ Человек» путала (2026-12-02)
}

// Верхняя панель на всех страницах (как в HubSpot): поиск по всей CRM, «+ Лид», язык, кто вошёл.
// Поиск — по имени и телефону; «/» или Ctrl+K — сразу в поиск. На телефоне то же, без имени (оно в «Ещё»).
export function TopBar({ onOpenLead, onNewLead, onAccount, userName, className, hideSearch, hideNew }: Props) {
  return (
    <header className={cn("flex h-14 shrink-0 items-center gap-3 bg-paper px-4 lg:px-6", className)}>
      {hideSearch ? <div className="flex-1" /> : <GlobalSearch onOpenLead={onOpenLead} className="min-w-0 max-w-[480px] flex-1" />}
      <div className="flex-1 max-lg:hidden" />
      <TopActions onNewLead={onNewLead} onAccount={onAccount} userName={userName} hideNew={hideNew} />
    </header>
  );
}

// «+ Лид», язык, кто вошел: в верхней панели, а на «Лидах» (компьютер) в строке заголовка
export function TopActions({ onNewLead, onAccount, userName, hideNew }: { onNewLead: () => void; onAccount?: () => void; userName?: string | null; hideNew?: boolean }) {
  const t = useT();
  return (
    <>
      {!hideNew && (
        <Button size="sm" variant="secondary" icon={<Plus size={16} />} onClick={onNewLead} className="max-sm:px-2.5" aria-label={t("nl.title")} data-tour="new-lead">
          <span className="max-sm:hidden">{t("top.newLead")}</span>
        </Button>
      )}
      {/* инструкция по CRM (2026-11-28): первый вход открывает ее сама, потом по этой кнопке */}
      <button onClick={openTour} aria-label={t("tour.help")} title={t("tour.help")} data-tour="tour-help"
              className="grid h-9 w-9 shrink-0 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
        <CircleHelp size={19} />
      </button>
      <LangSwitch sync />
      {userName && (
        <button onClick={onAccount} title={t("nav.account")}
                className="hidden items-center gap-2 rounded-control px-2 py-1.5 text-[14px] font-medium text-ink hover:bg-elevated lg:flex">
          <CircleUserRound size={18} className="text-muted" /> {userName}
        </button>
      )}
    </>
  );
}

function GlobalSearch({ onOpenLead, className }: { onOpenLead: (phone: string) => void; className?: string }) {
  const t = useT();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const dq = useDebounced(q.trim(), 200);
  const narrow = !useMediaQuery("(min-width: 640px)");

  const { data, isFetching } = useQuery({
    queryKey: ["leads", "search", dq],
    queryFn: () => fetchLeads({ search: dq, limit: 8, sort: "recent", clients: true }),
    enabled: dq.length >= 2,
    placeholderData: keepPreviousData,
  });
  const results = dq.length >= 2 ? data?.leads ?? [] : [];

  // «/» и Ctrl/Cmd+K — в поиск (не когда печатаешь в другом поле)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLElement && (e.target.closest("input, textarea, [contenteditable=true]"));
      if ((e.key === "k" && (e.metaKey || e.ctrlKey)) || (e.key === "/" && !typing)) {
        e.preventDefault();
        input.current?.focus();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    const onDown = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);

  useEffect(() => setHi(0), [dq]);

  const pick = (phone: string) => { setOpen(false); setQ(""); input.current?.blur(); onOpenLead(phone); };

  return (
    <div ref={box} className={cn("relative", className)}>
      <div className="flex h-9 items-center gap-2 rounded-control border border-line bg-paper px-3 focus-within:border-primary/60 focus-within:ring-2 focus-within:ring-primary/20">
        <Search size={16} className="shrink-0 text-muted" />
        <input
          ref={input} value={q} placeholder={narrow ? t("common.nameOrPhone") : t("top.search")}
          onChange={(e) => { setQ(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setHi((i) => Math.min(i + 1, results.length - 1)); }
            else if (e.key === "ArrowUp") { e.preventDefault(); setHi((i) => Math.max(i - 1, 0)); }
            else if (e.key === "Enter" && results[hi]) { e.preventDefault(); pick(results[hi].phone); }
            else if (e.key === "Escape") { setOpen(false); input.current?.blur(); }
          }}
          role="combobox" aria-expanded={open && dq.length >= 2} aria-controls="global-search-list" aria-autocomplete="list"
          className="min-w-0 flex-1 bg-transparent text-[14px] text-ink outline-none placeholder:text-muted"
        />
        {q ? (
          <button onClick={() => { setQ(""); input.current?.focus(); }} aria-label={t("common.clear")} className="text-muted hover:text-ink"><X size={14} /></button>
        ) : (
          <kbd className="hidden rounded border border-line px-1.5 text-[11px] text-muted lg:inline">/</kbd>
        )}
      </div>
      {open && dq.length >= 2 && (
        <ul id="global-search-list" role="listbox"
            className="absolute left-0 right-0 top-[calc(100%+6px)] z-30 max-h-[420px] overflow-y-auto rounded-card border border-line bg-surface py-1 shadow-lift">
          {results.length === 0 ? (
            <li className="px-4 py-3 text-[14px] text-muted">{isFetching ? t("common.loading") : t("common.nobodyFound")}</li>
          ) : results.map((l, i) => (
            <li key={l.phone} role="option" aria-selected={i === hi}>
              <button onMouseEnter={() => setHi(i)} onClick={() => pick(l.phone)}
                      className={cn("flex w-full items-center gap-3 px-3 py-2 text-left", i === hi && "bg-elevated")}>
                <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-elevated text-[12px] font-semibold text-muted">
                  {initials(l.name || l.whatsappName, l.phone)}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[14px] font-medium text-ink">{l.name || l.whatsappName || t("common.noName")}</span>
                  <span className="block truncate text-[12px] text-muted">{[formatPhone(l.phone), profileLine(l)].filter(Boolean).join(", ")}</span>
                </span>
                <StageBadge stage={l.funnelStage} label={l.funnelStageLabel} className="shrink-0" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
