import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { fetchCalls } from "@/lib/api";
import { profileLine } from "@/lib/format";
import type { CallItem } from "@/lib/types";

const CDMX = "America/Mexico_City";
const dayKey = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: CDMX });

function dayTitle(iso: string): string {
  const now = new Date();
  if (dayKey(iso) === dayKey(now.toISOString())) return "Сегодня";
  if (dayKey(iso) === dayKey(new Date(now.getTime() + 86_400_000).toISOString())) return "Завтра";
  const s = new Date(iso).toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long", timeZone: CDMX });
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// Созвоны: кто, когда (по Мехико), кто ведёт. Нажатие — карточка лида.
export function CallsScreen({ onOpenLead }: { onOpenLead: (phone: string) => void }) {
  const { data, isPending, isError, refetch } = useQuery({ queryKey: ["calls"], queryFn: fetchCalls, refetchInterval: 30_000 });

  const groups: { title: string; items: CallItem[] }[] = [];
  for (const c of data ?? []) {
    const title = dayTitle(c.at);
    const last = groups[groups.length - 1];
    if (last && last.title === title) last.items.push(c);
    else groups.push({ title, items: [c] });
  }

  return (
    <div className="px-4 py-4">
      <h1 className="text-xl text-ink">Созвоны</h1>
      {isPending ? (
        <div className="mt-4 space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-16 w-full rounded-card" />)}</div>
      ) : isError ? (
        <EmptyState title="Не загрузилось" action={<Button variant="secondary" size="sm" onClick={() => refetch()}>Повторить</Button>} />
      ) : groups.length === 0 ? (
        <EmptyState title="Созвонов нет" />
      ) : (
        groups.map((g) => (
          <section key={g.title} className="mt-5 first:mt-4">
            <h2 className="pb-2 text-[13px] font-semibold text-muted">{g.title}</h2>
            <ul className="divide-y divide-line rounded-card border border-line bg-surface">
              {g.items.map((c) => (
                <li key={c.phone + c.at}>
                  <button onClick={() => onOpenLead(c.phone)}
                          className="flex w-full items-center gap-4 px-4 py-3 text-left hover:bg-elevated focus-visible:bg-elevated focus-visible:outline-none">
                    <span className="w-14 shrink-0 font-display text-[17px] font-semibold text-ink tabnums">
                      {new Date(c.at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", timeZone: CDMX })}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15px] font-medium text-ink">{c.name || "Без имени"}</span>
                      <span className="block truncate text-[13px] text-muted">
                        {[profileLine(c), c.hasPhoto ? null : "без фото"].filter(Boolean).join(" · ") || c.funnelStageLabel}
                      </span>
                    </span>
                    {c.assignee && <span className="shrink-0 text-[13px] text-muted">{c.assignee}</span>}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))
      )}
    </div>
  );
}
