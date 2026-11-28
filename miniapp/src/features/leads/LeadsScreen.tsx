import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { Search, Download, X } from "lucide-react";
import { Input } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { LeadRowSkeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { LeadFiltersButton, LeadFiltersPanel, NO_FILTERS, filtersCount } from "./LeadFilters";
import { fetchLeads, downloads } from "@/lib/api";
import { STAGES, stageMeta } from "@/lib/stages";
import { useT } from "@/lib/i18n";
import { useDebounced } from "@/lib/useDebounced";
import type { LeadFilterValue, FunnelStage } from "@/lib/types";
import { LeadRow } from "./LeadRow";

interface Props {
  onOpenLead: (phone: string) => void;
  selected?: string | null;   // компьютер: открытый справа лид подсвечен в списке
  hideTitle?: boolean;        // компьютер: заголовок «Лиды» уже в шапке рабочего места
}

type View = "waiting" | "all";
const VIEW_KEY = "mm_crm_leads_view";

function readView(): View {
  try { return localStorage.getItem(VIEW_KEY) === "all" ? "all" : "waiting"; } catch { return "waiting"; }
}

// «Лиды» как входящие: сначала те, кто ждёт ответа человека (дольше ждущие сверху), рядом все.
// Список обновляется сам каждые 20 секунд.
export function LeadsScreen({ onOpenLead, selected, hideTitle }: Props) {
  const t = useT();
  const [view, setViewState] = useState<View>(readView);
  const [search, setSearch] = useState("");
  const [stage, setStage] = useState<FunnelStage | "">("");
  const [filters, setFilters] = useState<LeadFilterValue>(NO_FILTERS);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const debouncedSearch = useDebounced(search, 250);

  const setView = (v: View) => {
    chose.current = true;
    setViewState(v);
    try { localStorage.setItem(VIEW_KEY, v); } catch { /* приватный режим */ }
  };

  const query = useMemo(
    () => ({ search: debouncedSearch, stage: stage ? [stage] : [], sort: "recent" as const, limit: 100, view, filters }),
    [debouncedSearch, stage, view, filters],
  );

  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["leads", query],
    queryFn: () => fetchLeads(query),
    placeholderData: keepPreviousData,
    refetchInterval: 20_000,
  });

  const [exporting, setExporting] = useState(false);
  const onExport = async () => {
    if (exporting) return;
    setExporting(true);
    try { await downloads.leads(query); } catch { /* можно нажать ещё раз */ } finally { setExporting(false); }
  };

  const leads = data?.leads ?? [];
  const waiting = data?.waiting ?? 0;
  const filtered = Boolean(search || stage || filtersCount(filters));

  // Никто не ждёт ответа — открываем «Все», а не пустой список (сама выбрала вкладку — не трогаем)
  const chose = useRef(false);
  useEffect(() => {
    if (!chose.current && view === "waiting" && data && data.waiting === 0 && !filtered) setViewState("all");
  }, [data, view, filtered]);

  return (
    <div className="flex flex-col">
      <header className="sticky top-0 z-10 border-b border-line bg-paper/95 backdrop-blur">
        {/* компьютер (hideTitle): заголовок и выгрузка — в шапке рабочего места и в таблице, пустую строку не держим */}
        {!hideTitle && (
          <div className="flex items-center justify-between px-4 pb-3 pt-4">
            <h1 className="text-xl text-ink">{t("nav.leads")}</h1>
            <Button variant="ghost" size="sm" className="px-2" aria-label={t("leads.download")} title={t("leads.downloadCsv")}
                    onClick={onExport} disabled={exporting || leads.length === 0}>
              <Download size={18} className={cn(exporting && "animate-pulse")} />
            </Button>
          </div>
        )}

        <div role="tablist" className={cn("mx-4 grid grid-cols-2 gap-1 rounded-control bg-elevated p-1", hideTitle && "mt-3")}>
          {([["waiting", "leads.waiting"], ["all", "common.all"]] as const).map(([v, labelKey]) => (
            <button
              key={v}
              role="tab"
              aria-selected={view === v}
              onClick={() => setView(v)}
              className={cn(
                "flex h-9 items-center justify-center gap-2 rounded-[0.5rem] text-[14px] font-medium",
                "transition-colors duration-150 ease-standard focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
                view === v ? "bg-surface text-ink shadow-soft" : "text-muted hover:text-ink",
              )}
            >
              {t(labelKey)}
              {v === "waiting" && waiting > 0 && (
                <span className="min-w-[20px] rounded-md bg-danger px-1.5 text-[12px] font-semibold leading-5 text-surface tabnums">
                  {waiting}
                </span>
              )}
            </button>
          ))}
        </div>

        <div className="flex gap-2 px-4 pb-3 pt-3">
          <Input
            className="min-w-0 flex-1"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t("common.nameOrPhone")}
            inputMode="search"
            leading={<Search size={18} />}
            trailing={search ? (
              <button onClick={() => setSearch("")} aria-label={t("common.clear")} className="text-muted hover:text-ink">
                <X size={16} />
              </button>
            ) : null}
          />
          <select
            aria-label={t("common.stage")}
            value={stage}
            onChange={(e) => setStage(e.target.value as FunnelStage | "")}
            className={cn(
              "h-11 w-[42%] max-w-[180px] shrink-0 rounded-control border bg-surface px-3 text-[14px] outline-none",
              "focus:border-primary/60 focus:ring-2 focus:ring-primary/20",
              stage ? "border-primary/60 text-ink" : "border-line text-muted",
            )}
          >
            <option value="">{t("common.allStages")}</option>
            {(Object.keys(STAGES) as FunnelStage[]).map((s) => (
              <option key={s} value={s}>{stageMeta(s).label}</option>
            ))}
          </select>
          <LeadFiltersButton value={filters} open={filtersOpen} onToggle={() => setFiltersOpen((o) => !o)}
                             className="h-11 px-2.5" compact />
        </div>
        {filtersOpen && <LeadFiltersPanel value={filters} onChange={setFilters} className="border-t" />}
      </header>

      <div className="divide-y divide-line">
        {isPending ? (
          Array.from({ length: 6 }).map((_, i) => <LeadRowSkeleton key={i} />)
        ) : isError ? (
          <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
        ) : leads.length === 0 ? (
          filtered ? (
            <EmptyState title={t("common.nobodyFound")}
                        action={<Button variant="secondary" size="sm" onClick={() => { setSearch(""); setStage(""); }}>{t("common.reset")}</Button>} />
          ) : view === "waiting" ? (
            <EmptyState title={t("leads.emptyWaiting")}
                        action={<Button variant="secondary" size="sm" onClick={() => setView("all")}>{t("leads.allLeads")}</Button>} />
          ) : (
            <EmptyState title={t("leads.none")} />
          )
        ) : (
          leads.map((lead) => (
            <LeadRow key={lead.phone} lead={lead} onOpen={onOpenLead} selected={lead.phone === selected} />
          ))
        )}
      </div>
    </div>
  );
}
