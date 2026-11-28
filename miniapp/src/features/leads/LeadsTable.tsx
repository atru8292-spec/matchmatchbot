import { useMemo, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Search, X } from "lucide-react";
import { Input } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { StageBadge } from "@/components/ui/StageBadge";
import { cn } from "@/lib/cn";
import { LeadFiltersButton, LeadFiltersPanel, NO_FILTERS } from "./LeadFilters";
import { downloads, fetchLeads } from "@/lib/api";
import { DownloadButton } from "@/components/DownloadButton";
import { callWhen, relativeTime, senderPrefix, waitedLabel, waitedTone } from "@/lib/format";
import { STAGES, stageMeta } from "@/lib/stages";
import { useT } from "@/lib/i18n";
import { isHandler } from "@/lib/team";
import { useDebounced } from "@/lib/useDebounced";
import type { LeadFilterValue, FunnelStage, Lead } from "@/lib/types";

type View = "waiting" | "mine" | "all";
type SortKey = "name" | "age" | "stage" | "owner" | "call" | "last" | "wait";

const WAIT_TONE = { calm: "text-muted", warn: "text-accent-ink", late: "text-danger" } as const;
const STAGE_ORDER = Object.keys(STAGES) as FunnelStage[];

function sortValue(l: Lead, k: SortKey): string | number {
  switch (k) {
    case "name": return (l.name || l.whatsappName || "").toLowerCase();
    case "age": return l.age ?? 0;
    case "stage": return STAGE_ORDER.indexOf(l.funnelStage);
    case "owner": return l.owner || l.videocallAssignee || "";
    case "call": return l.videocallAt ? Date.parse(l.videocallAt) : 0;
    case "last": return l.lastMessageAt ? Date.parse(l.lastMessageAt) : 0;
    case "wait": return l.waitingSince ? -Date.parse(l.waitingSince) : -Infinity;
  }
}

// Таблица лидов (компьютер): вкладки-виды, поиск, этап, сортировка по клику на колонку, «показать ещё».
export function LeadsTable({ onOpen, selected, userName }: {
  onOpen: (phone: string) => void; selected: string | null; userName: string | null;
}) {
  const t = useT();
  const [view, setView] = useState<View>("all");
  const [search, setSearch] = useState("");
  const [stage, setStage] = useState<FunnelStage | "">("");
  const [filters, setFilters] = useState<LeadFilterValue>(NO_FILTERS);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [limit, setLimit] = useState(100);
  const [sort, setSort] = useState<{ k: SortKey; desc: boolean }>({ k: "last", desc: true });
  const q = useDebounced(search, 250);

  const query = useMemo(() => ({
    search: q, stage: stage ? [stage] : [], sort: "recent" as const, limit,
    view: view === "waiting" ? "waiting" as const : "all" as const,
    owner: view === "mine" && userName ? userName : undefined, filters,
  }), [q, stage, limit, view, userName, filters]);
  const { data, isPending, isError, refetch, isFetching } = useQuery({
    queryKey: ["leads", "table", query], queryFn: () => fetchLeads(query), placeholderData: keepPreviousData, refetchInterval: 30_000,
  });

  const rows = useMemo(() => {
    const list = [...(data?.leads ?? [])];
    list.sort((a, b) => {
      const x = sortValue(a, sort.k), y = sortValue(b, sort.k);
      const r = x < y ? -1 : x > y ? 1 : 0;
      return sort.desc ? -r : r;
    });
    return list;
  }, [data, sort]);

  const th = (k: SortKey, label: string, cls = "") => (
    <th className={cn("sticky top-0 z-10 bg-paper px-3 py-2 text-left text-[12px] font-semibold text-muted", cls)}>
      <button onClick={() => setSort((s) => ({ k, desc: s.k === k ? !s.desc : k === "last" || k === "wait" }))}
              className="inline-flex items-center gap-1 hover:text-ink">
        {label}
        {sort.k === k && (sort.desc ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}
      </button>
    </th>
  );

  const views: [View, string][] = [
    ["waiting", `${t("leads.waiting")}${data ? `, ${data.waiting}` : ""}`],
    ...(isHandler(userName) ? [["mine", t("leads.mine")] as [View, string]] : []),
    ["all", t("common.all")],
  ];

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-3 border-b border-line px-5 py-3">
        <div className="flex gap-1">
          {views.map(([v, label]) => (
            <button key={v} onClick={() => { setView(v); setLimit(100); }} aria-pressed={view === v}
                    className={cn("h-8 rounded-control px-3 text-[13px] font-medium transition-colors duration-150 ease-standard",
                                  view === v ? "bg-ink text-paper" : "text-muted hover:bg-elevated hover:text-ink")}>
              {label}
            </button>
          ))}
        </div>
        <Input className="h-9 w-64" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t("common.nameOrPhone")}
               leading={<Search size={16} />}
               trailing={search ? <button onClick={() => setSearch("")} aria-label={t("common.clear")} className="text-muted"><X size={14} /></button> : null} />
        <select aria-label={t("common.stage")} value={stage} onChange={(e) => setStage(e.target.value as FunnelStage | "")}
                className="h-9 rounded-control border border-line bg-surface px-2.5 text-[14px] text-ink outline-none focus:border-primary/60">
          <option value="">{t("common.allStages")}</option>
          {STAGE_ORDER.map((s) => <option key={s} value={s}>{stageMeta(s).label}</option>)}
        </select>
        <LeadFiltersButton value={filters} open={filtersOpen} onToggle={() => setFiltersOpen((o) => !o)} className="h-9" />
        <span className="ml-auto text-[13px] text-muted tabnums">{data ? t("table.count", { shown: rows.length, total: data.total }) : ""}</span>
        <DownloadButton onDownload={() => downloads.leads(query)} disabled={!rows.length} />
      </div>

      {filtersOpen && <LeadFiltersPanel value={filters} onChange={(v) => { setFilters(v); setLimit(100); }} />}
      <div className="min-h-0 flex-1 overflow-auto">
        {isPending ? (
          <div className="space-y-2 p-5">{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-9 w-full" />)}</div>
        ) : isError ? (
          <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
        ) : rows.length === 0 ? (
          <EmptyState title={view === "waiting" ? t("leads.emptyWaiting") : t("common.nobodyFound")} />
        ) : (
          <table className="w-full border-separate border-spacing-0 text-[14px]">
            <thead>
              <tr>
                {th("name", t("table.name"), "pl-5")}{th("age", t("table.age"))}{th("stage", t("common.stage"))}{th("owner", t("table.owner"))}
                {th("call", t("common.call"))}{th("last", t("table.last"))}{th("wait", t("table.wait"), "pr-5")}
              </tr>
            </thead>
            <tbody>
              {rows.map((l) => {
                const on = l.phone === selected;
                return (
                  <tr key={l.phone} onClick={() => onOpen(l.phone)} aria-selected={on}
                      className={cn("cursor-pointer [&>td]:border-b [&>td]:border-line [&>td]:px-3 [&>td]:py-2",
                                    on ? "bg-elevated" : "hover:bg-elevated/60")}>
                    <td className="!pl-5">
                      <div className="max-w-[220px] truncate font-medium text-ink">{l.name || l.whatsappName || t("common.noName")}</div>
                      <div className="max-w-[220px] truncate text-[12px] text-muted">{[l.profession, l.city].filter(Boolean).join(", ")}</div>
                    </td>
                    <td className="text-ink tabnums">{l.age ?? ""}</td>
                    <td><StageBadge stage={l.funnelStage} label={l.funnelStageLabel} /></td>
                    <td className="text-ink">{l.owner || l.videocallAssignee || <span className="text-muted">—</span>}</td>
                    <td className="whitespace-nowrap text-ink">{l.videocallAt ? callWhen(l.videocallAt) : ""}</td>
                    <td className="max-w-[340px]">
                      <div className="truncate text-muted">
                        <span className="text-ink/60">{senderPrefix(l.lastMessageDirection, l.lastMessageSender)}</span>{l.lastMessagePreview}
                      </div>
                      <div className="text-[12px] text-muted">{relativeTime(l.lastMessageAt)}</div>
                    </td>
                    <td className={cn("!pr-5 whitespace-nowrap font-semibold tabnums", WAIT_TONE[waitedTone(l.waitingSince)])}>
                      {l.waitingSince ? waitedLabel(l.waitingSince) : ""}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {data?.hasMore && (
          <div className="p-4 text-center">
            <Button variant="secondary" size="sm" disabled={isFetching} onClick={() => setLimit((n) => n + 100)}>{t("table.more")}</Button>
          </div>
        )}
      </div>
    </div>
  );
}
