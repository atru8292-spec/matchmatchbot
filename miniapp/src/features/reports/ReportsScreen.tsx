import { useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/cn";
import { fetchReport } from "@/lib/api";
import { OUTCOME_LABEL, OUTCOME_TONE } from "@/features/calls/callUi";
import type { CallOutcome } from "@/lib/types";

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
  const s = new Date(Date.UTC(y, m - 1, 15)).toLocaleDateString("ru-RU", { month: short ? "short" : "long", year: "numeric", timeZone: "UTC" });
  return s.charAt(0).toUpperCase() + s.slice(1).replace(" г.", "");
}
const usd = (n: number) => `$${Math.round(n).toLocaleString("en-US")}`;

// Отчёт за месяц: воронка с переходами, итоги созвонов, деньги, почему не купили, по менеджерам и по месяцам.
export function ReportsScreen() {
  const [month, setMonth] = useState(currentMonth);
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["report", month], queryFn: () => fetchReport(month), placeholderData: keepPreviousData,
  });
  const isCurrent = month >= currentMonth();
  const top = data?.funnel[0]?.value || 0;

  return (
    <div className="px-4 py-4">
      <div className="flex items-center gap-2">
        <h1 className="mr-auto text-xl text-ink">Отчёт</h1>
        <button onClick={() => setMonth((m) => shift(m, -1))} aria-label="Предыдущий месяц"
                className="grid h-9 w-9 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink"><ChevronLeft size={18} /></button>
        <span className="min-w-[132px] text-center text-[15px] font-medium text-ink">{monthName(month)}</span>
        <button onClick={() => setMonth((m) => shift(m, 1))} disabled={isCurrent} aria-label="Следующий месяц"
                className="grid h-9 w-9 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink disabled:opacity-30"><ChevronRight size={18} /></button>
      </div>

      {isPending ? (
        <div className="mt-5 space-y-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-28 w-full rounded-card" />)}</div>
      ) : isError || !data ? (
        <EmptyState title="Не загрузилось" action={<Button variant="secondary" size="sm" onClick={() => refetch()}>Повторить</Button>} />
      ) : (
        <div className="mt-5 grid gap-6 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
          <section className="lg:row-span-2">
            <h2 className="pb-2 text-[13px] font-semibold text-muted">
              За месяц · лиды из WhatsApp {data.leads.whatsapp}{data.leads.telegram ? `, из Telegram ${data.leads.telegram}` : ""}
            </h2>
            <ol className="space-y-3 rounded-card border border-line bg-surface p-4">
              {data.funnel.map((f) => {
                return (
                  <li key={f.key}>
                    <div className="flex items-baseline justify-between gap-3 text-[14px]">
                      <span className="text-ink">{f.label}</span>
                      <span className="font-semibold text-ink tabnums">{f.value}</span>
                    </div>
                    <div className="mt-1 h-2 rounded-full bg-elevated">
                      <div className="h-2 rounded-full bg-primary" style={{ width: `${top ? Math.max((f.value / top) * 100, f.value ? 2 : 0) : 0}%` }} />
                    </div>
                  </li>
                );
              })}
            </ol>
            <p className="mt-3 text-[14px] text-ink">
              Продажи: <span className="font-semibold">{usd(data.amount)}</span>
              {data.avgDaysToBuy !== null && <span className="text-muted"> · от первого сообщения до покупки в среднем {data.avgDaysToBuy} дн</span>}
            </p>
          </section>

          <section>
            <h2 className="pb-2 text-[13px] font-semibold text-muted">Итоги созвонов</h2>
            <div className="flex flex-wrap gap-2">
              {(Object.keys(OUTCOME_LABEL) as CallOutcome[]).map((o) => (
                <span key={o} className={cn("rounded-full px-3 py-1 text-[13px] font-medium", data.calls[o] ? OUTCOME_TONE[o] : "bg-elevated text-muted")}>
                  {OUTCOME_LABEL[o]} <span className="tabnums font-semibold">{data.calls[o]}</span>
                </span>
              ))}
            </div>
            {data.byManager.length > 0 && (
              <table className="mt-4 w-full text-[14px]">
                <thead><tr className="text-left text-[12px] text-muted"><th className="pb-1 font-semibold">Кто вёл</th><th className="pb-1 font-semibold">Созвонов</th><th className="pb-1 font-semibold">Купили</th></tr></thead>
                <tbody>
                  {data.byManager.map((m) => (
                    <tr key={m.name} className="border-t border-line"><td className="py-1.5 text-ink">{m.name}</td><td className="tabnums">{m.calls}</td><td className="tabnums">{m.bought}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <section>
            <h2 className="pb-2 text-[13px] font-semibold text-muted">Почему не купили · {data.notBought}</h2>
            {data.reasons.length ? (
              <ul className="space-y-1 text-[14px]">
                {data.reasons.map((r) => (
                  <li key={r.reason} className="flex justify-between gap-3"><span className="text-ink">{r.reason}</span><span className="tabnums text-muted">{r.count}</span></li>
                ))}
              </ul>
            ) : <p className="text-[14px] text-muted">Причины не указаны</p>}
          </section>

          <section className="lg:col-span-2">
            <h2 className="pb-2 text-[13px] font-semibold text-muted">По месяцам</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-[14px]">
                <thead><tr className="text-left text-[12px] text-muted"><th className="pb-1 font-semibold">Месяц</th><th className="pb-1 font-semibold">Лиды</th><th className="pb-1 font-semibold">Купили</th></tr></thead>
                <tbody>
                  {[...data.trend].reverse().map((t) => (
                    <tr key={t.month} className={cn("border-t border-line", t.month === month && "font-semibold")}>
                      <td className="py-1.5 text-ink">{monthName(t.month, true)}</td><td className="tabnums">{t.leads}</td><td className="tabnums">{t.bought}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
