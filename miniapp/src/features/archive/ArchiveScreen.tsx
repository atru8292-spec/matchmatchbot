import { useMemo, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Archive, Search, X } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { DownloadButton } from "@/components/DownloadButton";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { StageBadge } from "@/components/ui/StageBadge";
import { downloads, fetchLeads } from "@/lib/api";
import { formatPhone, initials, profileLine, relativeTime } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { DESKTOP, useMediaQuery } from "@/lib/useMediaQuery";
import { useDebounced } from "@/lib/useDebounced";
import type { Lead } from "@/lib/types";

// «Старые клиенты» (владелица 2026-11-29: «из лидов их убери и просто в отдельную вкладку старые клиенты»):
// лиды из WhatsApp, которые писали до запуска бота в Telegram. Поиск, карточка по нажатию, выгрузка в Excel.
const PAGE = 100;

export function ArchiveScreen({ onOpenLead }: { onOpenLead: (phone: string) => void }) {
  const t = useT();
  const desktop = useMediaQuery(DESKTOP);
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const q = useDebounced(search, 250);
  const query = useMemo(() => ({ archive: true, search: q, sort: "recent" as const, limit }), [q, limit]);
  const { data, isPending, isError, refetch, isFetching } = useQuery({
    queryKey: ["leads", "archive", query], queryFn: () => fetchLeads(query), placeholderData: keepPreviousData,
  });
  const list = data?.leads ?? [];
  const total = data?.total ?? 0;
  const name = (l: Lead) => l.name || l.whatsappName || formatPhone(l.phone);
  const last = (l: Lead) => l.lastInboundAt || l.lastMessageAt;

  return (
    <div className="flex flex-col pb-6">
      <PageHeader title={t("nav.archive")} sub={t("arch.sub")}
                  actions={<DownloadButton onDownload={() => downloads.leads({ archive: true, search: q, sort: "recent" })}
                                           compact={!desktop} disabled={!total} />} />
      <div className="space-y-3 px-4 pt-4 lg:px-0">
        <Input
          className="h-10 max-w-md"
          value={search}
          onChange={(e) => { setSearch(e.target.value); setLimit(PAGE); }}
          placeholder={t("common.nameOrPhone")}
          inputMode="search"
          leading={<Search size={17} />}
          trailing={search ? (
            <button onClick={() => setSearch("")} aria-label={t("common.clear")} className="text-muted"><X size={16} /></button>
          ) : null}
        />
        {isPending ? (
          <Card className="divide-y divide-line overflow-hidden">
            {Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="m-3 h-10 rounded-control" />)}
          </Card>
        ) : isError ? (
          <EmptyState icon={<Archive size={26} />} title={t("common.loadFailed")}
                      action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
        ) : list.length === 0 ? (
          <EmptyState icon={<Archive size={26} />} title={search ? t("common.nobodyFound") : t("arch.none")} />
        ) : desktop ? (
          <table className="w-full border-separate border-spacing-0 overflow-hidden rounded-card border border-line bg-surface text-[14px]">
            <thead>
              <tr className="[&>th]:border-b [&>th]:border-line [&>th]:bg-elevated/50 [&>th]:px-3 [&>th]:py-2 [&>th]:text-left [&>th]:text-[12px] [&>th]:font-semibold [&>th]:text-muted">
                <th className="!pl-4">{t("table.name")}</th><th>{t("arch.colAbout")}</th>
                <th>{t("arch.colStage")}</th><th className="!pr-4">{t("arch.colLast")}</th>
              </tr>
            </thead>
            <tbody>
              {list.map((l) => (
                <tr key={l.phone} onClick={() => onOpenLead(l.phone)}
                    className="cursor-pointer hover:bg-elevated/60 [&>td]:border-b [&>td]:border-line [&>td]:px-3 [&>td]:py-2 [&:last-child>td]:border-b-0">
                  <td className="!pl-4">
                    <span className="flex items-center gap-3">
                      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-elevated text-[12px] font-semibold text-muted">
                        {initials(l.name || l.whatsappName, l.phone)}
                      </span>
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-ink">{name(l)}</span>
                        <span className="block text-[12px] text-muted tabnums">{formatPhone(l.phone)}</span>
                      </span>
                    </span>
                  </td>
                  <td className="max-w-[280px] truncate text-muted">{profileLine(l)}</td>
                  <td><StageBadge stage={l.funnelStage} label={l.funnelStageLabel} /></td>
                  <td className="whitespace-nowrap !pr-4 text-muted">{last(l) ? relativeTime(last(l)) : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Card className="divide-y divide-line overflow-hidden">
            {list.map((l) => (
              <button key={l.phone} onClick={() => onOpenLead(l.phone)}
                      className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-elevated/60">
                <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-elevated text-[12px] font-semibold text-muted">
                  {initials(l.name || l.whatsappName, l.phone)}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] font-medium text-ink">{name(l)}</span>
                  <span className="block truncate text-[13px] text-muted">
                    {[profileLine(l), last(l) ? relativeTime(last(l)) : null].filter(Boolean).join(", ")}
                  </span>
                </span>
              </button>
            ))}
          </Card>
        )}
        {list.length > 0 && (
          <div className="flex items-center justify-between gap-3 px-1 text-[13px] text-muted">
            <span>{t("table.count", { shown: list.length, total })}</span>
            {total > list.length && (
              <Button variant="secondary" size="sm" disabled={isFetching} onClick={() => setLimit((n) => n + PAGE)}>
                {t("table.more")}
              </Button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
