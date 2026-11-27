import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ClipboardList, FileAudio } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { cn } from "@/lib/cn";
import { DESKTOP, useMediaQuery } from "@/lib/useMediaQuery";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { downloads, fetchCalls, fetchPastCalls } from "@/lib/api";
import { DownloadButton } from "@/components/DownloadButton";
import { clockTime, profileLine } from "@/lib/format";
import { locale, tr, useT } from "@/lib/i18n";
import { stageName } from "@/lib/stages";
import type { CallItem, PastCall } from "@/lib/types";
import { OUTCOME_TONE, OutcomeDialog, outcomeLabel, PrepDialog, UploadRecording } from "./callUi";

const CDMX = "America/Mexico_City";
const dayKey = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: CDMX });
const time = (iso: string) => clockTime(iso, CDMX);

function dayTitle(iso: string): string {
  const now = new Date();
  if (dayKey(iso) === dayKey(now.toISOString())) return tr("time.today");
  if (dayKey(iso) === dayKey(new Date(now.getTime() + 86_400_000).toISOString())) return tr("time.tomorrow");
  if (dayKey(iso) === dayKey(new Date(now.getTime() - 86_400_000).toISOString())) return tr("time.yesterday");
  const s = new Date(iso).toLocaleDateString(locale(), { weekday: "long", day: "numeric", month: "long", timeZone: CDMX });
  return s.charAt(0).toUpperCase() + s.slice(1);
}

type CallsTab = "upcoming" | "awaiting" | "past";

// Созвоны тремя вкладками (2026-11-27): «Предстоящие» (подготовка), «Ждут итога» (отметить итог,
// загрузить запись), «Прошедшие» — все прошлые созвоны таблицей: когда, кто, кто вёл, итог, запись.
export function CallsScreen({ onOpenLead }: { onOpenLead: (phone: string) => void }) {
  const t = useT();
  const { data, isPending, isError, refetch } = useQuery({ queryKey: ["calls"], queryFn: fetchCalls, refetchInterval: 30_000 });
  const [prep, setPrep] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<{ phone: string; callId?: number | null; assignee?: string | null } | null>(null);
  const [tabState, setTab] = useState<CallsTab | null>(null);

  const groups: { title: string; items: CallItem[] }[] = [];
  const awaitingPhones = new Set((data?.awaitingOutcome ?? []).map((c) => c.phone));
  const upcoming = (data?.upcoming ?? []).filter((x) => !awaitingPhones.has(x.phone) && Date.parse(x.at) > Date.now() - 3_600_000);
  for (const c of upcoming) {
    const title = dayTitle(c.at);
    const last = groups[groups.length - 1];
    if (last && last.title === title) last.items.push(c);
    else groups.push({ title, items: [c] });
  }
  const awaiting = data?.awaitingOutcome ?? [];
  // по умолчанию: есть без итога — туда, иначе ближайшие
  const tab: CallsTab = tabState ?? (awaiting.length ? "awaiting" : "upcoming");

  return (
    <div className="pb-6">
      <PageHeader<CallsTab>
        title={t("nav.calls")}
        tabs={[
          { id: "upcoming", label: t("calls.tabUpcoming"), count: data ? upcoming.length : undefined },
          { id: "awaiting", label: t("calls.tabAwaiting"), count: data ? awaiting.length : undefined, alert: true },
          { id: "past", label: t("calls.tabPast") },
        ]}
        tab={tab} onTab={setTab}
      />
      <div className="px-4 lg:px-0">
        {tab === "past" ? (
          <PastCalls onOpenLead={onOpenLead} onOutcome={(phone, callId, assignee) => setOutcome({ phone, callId, assignee })} />
        ) : isPending ? (
          <div className="mt-4 space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-16 w-full rounded-card" />)}</div>
        ) : isError ? (
          <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
        ) : tab === "awaiting" ? (
          awaiting.length === 0 ? <EmptyState title={t("calls.noneAwaiting")} /> : (
            <ul className="mt-4 divide-y divide-line rounded-card border border-line bg-surface">
              {awaiting.map((c) => (
                <li key={c.phone + c.at} className="px-4 py-3">
                  <Row c={c} onOpen={() => onOpenLead(c.phone)} timeLabel={time(c.at)} dayLabel={dayTitle(c.at)} />
                  <div className="mt-2.5 flex flex-wrap items-center gap-2 pl-[72px]">
                    <Button size="sm" onClick={() => setOutcome({ phone: c.phone, callId: c.callId, assignee: c.assignee })}>{t("common.outcome")}</Button>
                    {c.recordingStatus === "done" ? (
                      <span className="text-[13px] text-success">{t("calls.recDone")}</span>
                    ) : c.recordingStatus === "processing" ? (
                      <span className="text-[13px] text-muted">{t("calls.recProcessing")}</span>
                    ) : (
                      <UploadRecording phone={c.phone} callAt={c.at} />
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )
        ) : groups.length === 0 ? (
          <EmptyState title={t("calls.noneUpcoming")} />
        ) : (
          groups.map((g) => (
            <section key={g.title} className="mt-5">
              <h2 className="pb-2 text-[13px] font-semibold text-muted">{g.title}</h2>
              <ul className="divide-y divide-line rounded-card border border-line bg-surface">
                {g.items.map((c) => (
                  <li key={c.phone + c.at} className="flex items-center gap-2 px-4 py-3">
                    <div className="min-w-0 flex-1"><Row c={c} onOpen={() => onOpenLead(c.phone)} timeLabel={time(c.at)} /></div>
                    <Button variant="secondary" size="sm" icon={<ClipboardList size={15} />} onClick={() => setPrep(c.phone)}>
                      {t("common.prep")}
                    </Button>
                  </li>
                ))}
              </ul>
            </section>
          ))
        )}
      </div>
      {prep && <PrepDialog phone={prep} open onOpenChange={(o) => !o && setPrep(null)} />}
      {outcome && (
        <OutcomeDialog phone={outcome.phone} callId={outcome.callId} callAssignee={outcome.assignee} open onOpenChange={(o) => !o && setOutcome(null)} />
      )}
    </div>
  );
}

const dateShort = (iso: string) => new Date(iso).toLocaleDateString(locale(), { day: "numeric", month: "short", timeZone: CDMX });

// «Прошедшие»: таблица на компьютере, список на телефоне. Без итога — кнопка «Итог» прямо в строке.
function PastCalls({ onOpenLead, onOutcome }: { onOpenLead: (phone: string) => void; onOutcome: (phone: string, callId: number | null, assignee: string | null) => void }) {
  const t = useT();
  const desktop = useMediaQuery(DESKTOP);
  const [pages, setPages] = useState(1);
  const q = useQuery({
    queryKey: ["calls", "past", pages],
    queryFn: async () => {
      const all: PastCall[] = [];
      let more = false;
      for (let i = 0; i < pages; i++) {
        const r = await fetchPastCalls(i * 100);
        all.push(...r.calls); more = r.hasMore;
        if (!r.hasMore) break;
      }
      return { calls: all, hasMore: more };
    },
    placeholderData: keepPreviousData,
  });
  if (q.isPending) return <div className="mt-4 space-y-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-12 w-full" />)}</div>;
  if (q.isError) return <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => q.refetch()}>{t("common.retry")}</Button>} />;
  const calls = q.data.calls;
  if (!calls.length) return <EmptyState title={t("calls.nonePast")} />;

  const result = (c: PastCall) => c.outcome ? (
    <span className={cn("inline-flex rounded-full px-2 py-0.5 text-[12px] font-medium", OUTCOME_TONE[c.outcome])}>{outcomeLabel(c.outcome)}</span>
  ) : (
    <Button size="sm" variant="secondary" onClick={(e) => { e.stopPropagation(); onOutcome(c.phone, c.callId, c.assignee); }}>{t("common.outcome")}</Button>
  );
  const rec = (c: PastCall) => c.recordingStatus === "done"
    ? <span className="inline-flex items-center gap-1 text-[13px] text-ink"><FileAudio size={14} className="text-muted" />{c.durationSec ? t("calls.min", { n: Math.max(1, Math.round(c.durationSec / 60)) }) : t("calls.recShort")}</span>
    : c.recordingStatus === "processing" ? <span className="text-[13px] text-muted">{t("calls.recProcessing")}</span>
    : <span className="text-[13px] text-muted">—</span>;
  const extra = (c: PastCall) => c.amount ? `$${c.amount.toLocaleString("en-US")}` : c.outcomeReason || "";

  return (
    <>
      <div className="mt-4 flex justify-end"><DownloadButton onDownload={downloads.pastCalls} /></div>
      {desktop ? (
        <table className="mt-3 w-full border-separate border-spacing-0 overflow-hidden rounded-card border border-line bg-surface text-[14px]">
          <thead>
            <tr className="[&>th]:border-b [&>th]:border-line [&>th]:bg-elevated/50 [&>th]:px-3 [&>th]:py-2 [&>th]:text-left [&>th]:text-[12px] [&>th]:font-semibold [&>th]:text-muted">
              <th className="!pl-4">{t("calls.colWhen")}</th><th>{t("table.name")}</th><th>{t("calls.colWho")}</th>
              <th>{t("common.outcome")}</th><th></th><th className="!pr-4">{t("calls.colRec")}</th>
            </tr>
          </thead>
          <tbody>
            {calls.map((c) => (
              <tr key={`${c.callId ?? "v"}-${c.phone}-${c.at}`} onClick={() => onOpenLead(c.phone)}
                  className="cursor-pointer hover:bg-elevated/60 [&>td]:border-b [&>td]:border-line [&>td]:px-3 [&>td]:py-2.5 [&:last-child>td]:border-b-0">
                <td className="!pl-4 whitespace-nowrap">
                  <span className="font-medium text-ink tabnums">{c.at ? dateShort(c.at) : ""}</span>
                  <span className="ml-2 text-muted tabnums">{c.at ? time(c.at) : ""}</span>
                </td>
                <td className="max-w-[280px]">
                  <div className="truncate font-medium text-ink">{c.name || t("common.noName")}</div>
                  <div className="truncate text-[12px] text-muted">{profileLine(c)}</div>
                </td>
                <td className="text-ink">{c.assignee || <span className="text-muted">—</span>}</td>
                <td>{result(c)}</td>
                <td className="max-w-[200px] truncate text-[13px] text-muted">{extra(c)}</td>
                <td className="!pr-4 whitespace-nowrap">{rec(c)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <ul className="mt-3 divide-y divide-line rounded-card border border-line bg-surface">
          {calls.map((c) => (
            <li key={`${c.callId ?? "v"}-${c.phone}-${c.at}`}>
              <button onClick={() => onOpenLead(c.phone)} className="flex w-full items-center gap-3 px-4 py-3 text-left">
                <span className="w-14 shrink-0 leading-tight">
                  <span className="block text-[14px] font-semibold text-ink tabnums">{c.at ? dateShort(c.at) : ""}</span>
                  <span className="block text-[12px] text-muted tabnums">{c.at ? time(c.at) : ""}</span>
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] font-medium text-ink">{c.name || t("common.noName")}</span>
                  <span className="block truncate text-[13px] text-muted">{[c.assignee, extra(c)].filter(Boolean).join(" · ")}</span>
                </span>
                <span className="shrink-0">{result(c)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {q.data.hasMore && (
        <div className="p-4 text-center">
          <Button variant="secondary" size="sm" disabled={q.isFetching} onClick={() => setPages((n) => n + 1)}>{t("table.more")}</Button>
        </div>
      )}
    </>
  );
}

function Row({ c, onOpen, timeLabel, dayLabel }: { c: CallItem; onOpen: () => void; timeLabel: string; dayLabel?: string }) {
  const t = useT();
  const facts = [profileLine(c), c.hasPhoto ? null : t("calls.noPhoto")].filter(Boolean).join(" · ")
    || stageName(c.funnelStage, c.funnelStageLabel);
  return (
    <button onClick={onOpen} className="flex w-full items-center gap-4 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 rounded-control">
      <span className="w-14 shrink-0 leading-tight">
        <span className="block font-display text-[16px] font-semibold text-ink tabnums">{timeLabel}</span>
        {dayLabel && <span className="block text-[12px] text-muted">{dayLabel}</span>}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] font-medium text-ink">{c.name || t("common.noName")}</span>
        <span className="block truncate text-[13px] text-muted">{facts}{c.assignee ? t("prep.handledBy", { name: c.assignee }) : ""}</span>
      </span>
    </button>
  );
}
