import { useState } from "react";
import { DownloadButton } from "@/components/DownloadButton";
import { PageHeader } from "@/components/PageHeader";
import { money, moneyLine, productLabel, reasonLabel } from "@/features/deals/dealUi";
import { downloads } from "@/lib/api";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { fetchReport } from "@/lib/api";
import { OUTCOMES, outcomeLabel } from "@/features/calls/callUi";
import { locale, useT, type Key } from "@/lib/i18n";

const CDMX = "America/Mexico_City";

function currentMonth(): string {
  return new Date().toLocaleDateString("en-CA", { timeZone: CDMX }).slice(0, 7);
}
function shift(month: string, d: number): string {
  const [y, m] = month.split("-").map(Number);
  const t = new Date(Date.UTC(y, m - 1 + d, 1));
  return `${t.getUTCFullYear()}-${String(t.getUTCMonth() + 1).padStart(2, "0")}`;
}
function monthName(month: string, short = false): string {
  const [y, m] = month.split("-").map(Number);
  const s = new Date(Date.UTC(y, m - 1, 15)).toLocaleDateString(locale(), { month: short ? "short" : "long", year: "numeric", timeZone: "UTC" });
  return s.charAt(0).toUpperCase() + s.slice(1).replace(" г.", "");
}
const usd = (n: number) => `$${Math.round(n).toLocaleString("en-US")}`;

// Шаги воронки приходят с сервера по-русски; для английского — словарь по ключу шага.
const FUNNEL_KEY: Record<string, Key> = {
  leads: "repf.leads", qualified: "repf.qualified", pitched: "repf.pitched",
  call: "repf.call", held: "repf.held", bought: "repf.bought",
};
// подписи воронки свои (не с сервера): «Купили» здесь — купившие из новых лидов этого месяца, а не все продажи
function funnelLabel(f: { key: string; label: string }, t: (k: Key) => string): string {
  const key = FUNNEL_KEY[f.key];
  return key ? t(key) : f.label;
}

// Отчёт за месяц: воронка с переходами, итоги созвонов, деньги, почему не купили, по менеджерам и по месяцам.
export function ReportsScreen() {
  const t = useT();
  const [month, setMonth] = useState(currentMonth);
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["report", month], queryFn: () => fetchReport(month), placeholderData: keepPreviousData,
  });
  const isCurrent = month >= currentMonth();
  const top = data?.funnel[0]?.value || 0;
  // сделки (план Риты): доля выигранных = купили / (купили + не купили), дни — среднее по купившим
  const d = data?.deals;
  const wonAll = d ? d.agency.won + d.event.won : 0;
  const lostAll = d ? d.agency.lost + d.event.lost : 0;
  const daysAll = d && wonAll
    ? (() => {
        const parts = (["agency", "event"] as const).filter((k) => d[k].daysToClose != null && d[k].won);
        const w = parts.reduce((a, k) => a + d[k].won, 0);
        return w ? Math.round((parts.reduce((a, k) => a + d[k].daysToClose! * d[k].won, 0) / w) * 10) / 10 : null;
      })()
    : null;

  return (
    <div className="pb-6">
      <PageHeader title={t("rep.title")} actions={<>
        <button onClick={() => setMonth((m) => shift(m, -1))} aria-label={t("rep.prev")}
                className="grid h-9 w-9 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink"><ChevronLeft size={18} /></button>
        <span className="min-w-[132px] text-center text-[15px] font-medium text-ink">{monthName(month)}</span>
        <button onClick={() => setMonth((m) => shift(m, 1))} disabled={isCurrent} aria-label={t("rep.next")}
                className="grid h-9 w-9 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink disabled:opacity-30"><ChevronRight size={18} /></button>
        <DownloadButton onDownload={() => downloads.report(month)} compact />
      </>} />
      <div className="px-4 lg:px-0">

      {isPending ? (
        <div className="mt-5 space-y-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-28 w-full rounded-card" />)}</div>
      ) : isError || !data ? (
        <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
      ) : (
        <>
        {/* главные цифры месяца — строкой, без одинаковых карточек. Деньги — что реально пришло (план Риты) */}
        <dl className="mt-5 flex flex-wrap gap-x-10 gap-y-3">
          {[
            ...(d ? [[t("rep.receivedAgency"), moneyLine(d.agency.received) || "$0"],
                     [t("rep.receivedEvent"), moneyLine(d.event.received) || money(0, "MXN")]]
                  : [[t("rep.received"), usd(data.amount)]]),
            [t("rep.wonDeals"), String(d ? d.agency.won + d.event.won : data.funnel.find((f) => f.key === "bought")?.value ?? 0)],
            [t("rep.winRate"), d && wonAll + lostAll ? `${Math.round((wonAll * 1000) / (wonAll + lostAll)) / 10}%` : "—"],
            [t("rep.cycle"), daysAll !== null ? String(daysAll) : data.avgDaysToBuy !== null ? String(data.avgDaysToBuy) : "—"],
          ].map(([k, v]) => (
            <div key={k}>
              <dt className="text-[13px] text-muted">{k}</dt>
              <dd className="text-[20px] font-semibold leading-tight text-ink tabnums">{v}</dd>
            </div>
          ))}
        </dl>
        <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] [&>section]:min-w-0">
          <section className="lg:row-span-2">
            <h2 className="pb-2 text-[13px] font-semibold text-muted">
              {t("rep.month", { n: data.leads.whatsapp })}{data.leads.telegram ? t("rep.monthTg", { n: data.leads.telegram }) : ""}
            </h2>
            <ol className="space-y-3 rounded-card border border-line bg-surface p-4">
              {data.funnel.map((f) => {
                return (
                  <li key={f.key}>
                    <div className="flex items-baseline justify-between gap-3 text-[14px]">
                      <span className="text-ink">{funnelLabel(f, t)}</span>
                      <span className="tabnums">
                        <span className="font-semibold text-ink">{f.value}</span>
                        {f.key !== "leads" && top > 0 && <span className="ml-2 text-[12px] text-muted">{t("rep.ofLeads", { p: Math.round((f.value / top) * 100) })}</span>}
                      </span>
                    </div>
                    <div className="mt-1 h-2 rounded-full bg-elevated">
                      <div className="h-2 rounded-full bg-primary" style={{ width: `${top ? Math.max((f.value / top) * 100, f.value ? 2 : 0) : 0}%` }} />
                    </div>
                  </li>
                );
              })}
            </ol>

          </section>

          <section>
            <h2 className="pb-2 text-[13px] font-semibold text-muted">{t("rep.outcomes")}</h2>
            <ul className="space-y-1 text-[14px]">
              {OUTCOMES.map((o) => (
                <li key={o} className="flex justify-between gap-3">
                  <span className={data.calls[o] ? "text-ink" : "text-muted"}>{outcomeLabel(o)}</span>
                  <span className="tabnums text-muted">{data.calls[o]}</span>
                </li>
              ))}
            </ul>
            {data.byManager.length > 0 && (
              <table className="mt-4 w-full text-[14px]">
                <thead><tr className="text-left text-[12px] text-muted"><th className="pb-1 font-semibold">{t("rep.who")}</th><th className="pb-1 font-semibold">{t("rep.calls")}</th><th className="pb-1 font-semibold">{t("rep.bought")}</th></tr></thead>
                <tbody>
                  {data.byManager.map((m) => (
                    <tr key={m.name} className="border-t border-line"><td className="py-1.5 text-ink">{m.name}</td><td className="tabnums">{m.calls}</td><td className="tabnums">{m.bought}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <section>
            <h2 className="pb-2 text-[13px] font-semibold text-muted">{t("rep.whyNot", { n: d ? lostAll : data.notBought })}</h2>
            {d && d.lostReasons.length ? (
              <ul className="space-y-1 text-[14px]">
                {d.lostReasons.map((r) => (
                  <li key={r.reason} className="flex justify-between gap-3"><span className="text-ink">{reasonLabel(r.reason)}</span><span className="tabnums text-muted">{r.count}</span></li>
                ))}
              </ul>
            ) : data.reasons.length ? (
              <ul className="space-y-1 text-[14px]">
                {data.reasons.map((r) => (
                  <li key={r.reason} className="flex justify-between gap-3"><span className="text-ink">{r.reason}</span><span className="tabnums text-muted">{r.count}</span></li>
                ))}
              </ul>
            ) : <p className="text-[14px] text-muted">{t("rep.noReasons")}</p>}
          </section>

          {data.cohort && (
            <section>
              <h2 className="pb-1 text-[13px] font-semibold text-muted">{t("rep.cohort")}</h2>
              <p className="pb-2 text-[12px] text-muted">{t("rep.cohortSub")}</p>
              <ul className="space-y-1 text-[14px]">
                {([
                  [t("rep.cohortLeads"), data.cohort.leads, null],
                  [t("rep.cohortCall"), data.cohort.call, data.cohort.leads],
                  [t("rep.cohortAgency"), data.cohort.won_agency, data.cohort.leads],
                  [t("rep.cohortEvent"), data.cohort.won_event, data.cohort.leads],
                ] as [string, number, number | null][]).map(([k, v, of]) => (
                  <li key={k} className="flex justify-between gap-3">
                    <span className={v ? "text-ink" : "text-muted"}>{k}</span>
                    <span className="tabnums text-ink">{v}{of ? <span className="ml-2 text-[12px] text-muted">{Math.round((v * 100) / of)}%</span> : null}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {data.confirmations && (
            <section>
              <h2 className="pb-1 text-[13px] font-semibold text-muted">{t("rep.confirm")}</h2>
              <p className="pb-2 text-[12px] text-muted">{t("rep.confirmSub", { n: data.confirmations.sent })}</p>
              <ul className="space-y-1 text-[14px]">
                {([
                  ["rep.cConfirmed", data.confirmations.confirmed], ["rep.cRescheduled", data.confirmations.rescheduled],
                  ["rep.cCancelled", data.confirmations.cancelled], ["rep.cText", data.confirmations.text],
                  ["rep.cNoAnswer", data.confirmations.noAnswer],
                ] as [Key, number][]).map(([k, v]) => (
                  <li key={k} className="flex justify-between gap-3">
                    <span className={v ? "text-ink" : "text-muted"}>{t(k)}</span>
                    <span className="tabnums text-muted">{v}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {d && (
            <section className="lg:col-span-2">
              <h2 className="pb-2 text-[13px] font-semibold text-muted">{t("rep.deals")}</h2>
              <div className="overflow-x-auto rounded-card border border-line bg-surface">
                <table className="w-full min-w-[720px] text-[14px]">
                  <thead>
                    <tr className="text-left text-[12px] text-muted [&>th]:px-3 [&>th]:py-2 [&>th]:font-semibold">
                      <th>{t("rep.pipeline")}</th><th>{t("rep.won")}</th><th>{t("rep.lost")}</th><th>{t("rep.winRate")}</th>
                      <th>{t("rep.openNow")}</th><th>{t("rep.value")}</th><th>{t("rep.received")}</th>
                      <th>{t("rep.callsToClose")}</th><th>{t("rep.daysToClose")}</th><th>{t("rep.newLeadsWon")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(["agency", "event"] as const).map((k) => {
                      const r = d[k];
                      return (
                        <tr key={k} className="border-t border-line tabnums [&>td]:px-3 [&>td]:py-2">
                          <td className="font-medium text-ink">{productLabel(k)}</td><td>{r.won}</td><td>{r.lost}</td>
                          <td>{r.winRate != null ? `${r.winRate}%` : "—"}</td><td>{r.open}</td>
                          <td className="whitespace-nowrap">{moneyLine(r.value) || "—"}</td><td className="whitespace-nowrap font-medium text-ink">{moneyLine(r.received) || "—"}</td>
                          <td>{r.callsToClose ?? "—"}</td><td>{r.daysToClose ?? "—"}</td><td>{r.wonNewLeads}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          <section className="lg:col-span-2">
            <h2 className="pb-2 text-[13px] font-semibold text-muted">{t("rep.byMonth")}</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-[14px]">
                <thead><tr className="text-left text-[12px] text-muted"><th className="pb-1 font-semibold">{t("rep.monthCol")}</th><th className="pb-1 font-semibold">{t("rep.leads")}</th><th className="pb-1 font-semibold">{t("rep.bought")}</th></tr></thead>
                <tbody>
                  {[...data.trend].reverse().map((row) => (
                    <tr key={row.month} className={cn("border-t border-line", row.month === month && "font-semibold")}>
                      <td className="py-1.5 text-ink">{monthName(row.month, true)}</td><td className="tabnums">{row.leads}</td><td className="tabnums">{row.bought}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
        </>
      )}
      </div>
    </div>
  );
}
