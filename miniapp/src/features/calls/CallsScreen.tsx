import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ClipboardList } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { fetchCalls } from "@/lib/api";
import { profileLine } from "@/lib/format";
import type { CallItem } from "@/lib/types";
import { OutcomeDialog, PrepDialog, UploadRecording } from "./callUi";

const CDMX = "America/Mexico_City";
const dayKey = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: CDMX });
const time = (iso: string) => new Date(iso).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", timeZone: CDMX });

function dayTitle(iso: string): string {
  const now = new Date();
  if (dayKey(iso) === dayKey(now.toISOString())) return "Сегодня";
  if (dayKey(iso) === dayKey(new Date(now.getTime() + 86_400_000).toISOString())) return "Завтра";
  if (dayKey(iso) === dayKey(new Date(now.getTime() - 86_400_000).toISOString())) return "Вчера";
  const s = new Date(iso).toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long", timeZone: CDMX });
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// Созвоны: сверху прошедшие без итога (отметить итог, загрузить запись), ниже ближайшие (подготовка).
export function CallsScreen({ onOpenLead }: { onOpenLead: (phone: string) => void }) {
  const { data, isPending, isError, refetch } = useQuery({ queryKey: ["calls"], queryFn: fetchCalls, refetchInterval: 30_000 });
  const [prep, setPrep] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<CallItem | null>(null);

  const groups: { title: string; items: CallItem[] }[] = [];
  const awaitingPhones = new Set((data?.awaitingOutcome ?? []).map((c) => c.phone));
  for (const c of (data?.upcoming ?? []).filter((x) => !awaitingPhones.has(x.phone) && Date.parse(x.at) > Date.now() - 3_600_000)) {
    const title = dayTitle(c.at);
    const last = groups[groups.length - 1];
    if (last && last.title === title) last.items.push(c);
    else groups.push({ title, items: [c] });
  }
  const awaiting = data?.awaitingOutcome ?? [];

  return (
    <div className="px-4 py-4">
      <h1 className="text-xl text-ink">Созвоны</h1>
      {isPending ? (
        <div className="mt-4 space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-16 w-full rounded-card" />)}</div>
      ) : isError ? (
        <EmptyState title="Не загрузилось" action={<Button variant="secondary" size="sm" onClick={() => refetch()}>Повторить</Button>} />
      ) : (
        <>
          {awaiting.length > 0 && (
            <section className="mt-4">
              <h2 className="pb-2 text-[13px] font-semibold text-danger">Ждут итога · {awaiting.length}</h2>
              <ul className="divide-y divide-line rounded-card border border-line bg-surface">
                {awaiting.map((c) => (
                  <li key={c.phone + c.at} className="px-4 py-3">
                    <Row c={c} onOpen={() => onOpenLead(c.phone)} timeLabel={`${dayTitle(c.at).toLowerCase()}, ${time(c.at)}`} />
                    <div className="mt-2.5 flex flex-wrap items-center gap-2 pl-[72px]">
                      <Button size="sm" onClick={() => setOutcome(c)}>Итог</Button>
                      {c.recordingStatus === "done" ? (
                        <span className="text-[13px] text-success">Запись разобрана</span>
                      ) : c.recordingStatus === "processing" ? (
                        <span className="text-[13px] text-muted">Запись разбирается</span>
                      ) : (
                        <UploadRecording phone={c.phone} callAt={c.at} />
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {groups.length === 0 && awaiting.length === 0 ? (
            <EmptyState title="Созвонов нет" />
          ) : (
            groups.map((g) => (
              <section key={g.title} className="mt-5">
                <h2 className="pb-2 text-[13px] font-semibold text-muted">{g.title}</h2>
                <ul className="divide-y divide-line rounded-card border border-line bg-surface">
                  {g.items.map((c) => (
                    <li key={c.phone + c.at} className="flex items-center gap-2 px-4 py-3">
                      <div className="min-w-0 flex-1"><Row c={c} onOpen={() => onOpenLead(c.phone)} timeLabel={time(c.at)} /></div>
                      <Button variant="secondary" size="sm" icon={<ClipboardList size={15} />} onClick={() => setPrep(c.phone)}>
                        Подготовка
                      </Button>
                    </li>
                  ))}
                </ul>
              </section>
            ))
          )}
        </>
      )}
      {prep && <PrepDialog phone={prep} open onOpenChange={(o) => !o && setPrep(null)} />}
      {outcome && (
        <OutcomeDialog phone={outcome.phone} callId={outcome.callId} open onOpenChange={(o) => !o && setOutcome(null)} />
      )}
    </div>
  );
}

function Row({ c, onOpen, timeLabel }: { c: CallItem; onOpen: () => void; timeLabel: string }) {
  const facts = [profileLine(c), c.hasPhoto ? null : "без фото"].filter(Boolean).join(" · ") || c.funnelStageLabel;
  return (
    <button onClick={onOpen} className="flex w-full items-center gap-4 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 rounded-control">
      <span className="w-14 shrink-0 font-display text-[16px] font-semibold leading-tight text-ink tabnums">{timeLabel}</span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] font-medium text-ink">{c.name || "Без имени"}</span>
        <span className="block truncate text-[13px] text-muted">{facts}{c.assignee ? ` · ведёт ${c.assignee}` : ""}</span>
      </span>
    </button>
  );
}
