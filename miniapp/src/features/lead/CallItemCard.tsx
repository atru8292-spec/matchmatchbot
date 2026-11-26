import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { addTask } from "@/lib/api";
import { Loader2, Phone } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { formatClock } from "@/lib/format";
import { useT } from "@/lib/i18n";
import type { TimelineItem } from "@/lib/types";
import { CallSummaryView, OUTCOME_TONE, OutcomeDialog, TranscriptButton, outcomeLabel } from "@/features/calls/callUi";

type CallItem = Extract<TimelineItem, { kind: "call" }>;

// Созвон в ленте карточки: итог, кратко о разговоре; по нажатию — весь разбор и расшифровка.
export function CallItemCard({ item, phone }: { item: CallItem; phone: string }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [outcome, setOutcome] = useState(false);
  const [followUpDone, setFollowUpDone] = useState(false);
  const qc = useQueryClient();
  const taskM = useMutation({
    mutationFn: () => {
      const f = item.summary!.followUp!;
      const due = new Date(); due.setDate(due.getDate() + f.inDays); due.setHours(18, 0, 0, 0);
      return addTask(phone, { title: f.text, dueAt: due.toISOString() });
    },
    onSuccess: () => { setFollowUpDone(true); qc.invalidateQueries({ queryKey: ["lead", phone] }); qc.invalidateQueries({ queryKey: ["tasks"] }); },
  });
  const id = Number(item.id.replace(/\D/g, ""));
  const minutes = item.durationSec ? Math.round(item.durationSec / 60) : null;
  return (
    <div className="rounded-card border border-line bg-surface px-3.5 py-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Phone size={14} className="text-primary" />
        <span className="text-[14px] font-semibold text-ink">{t("common.call")}{minutes ? ` · ${t("unit.min", { n: minutes })}` : ""}</span>
        {item.createdBy && <span className="text-[13px] text-muted">· {item.createdBy}</span>}
        {item.outcome && (
          <span className={cn("rounded-full px-2 py-0.5 text-[12px] font-semibold", OUTCOME_TONE[item.outcome])}>
            {outcomeLabel(item.outcome)}
          </span>
        )}
        <span className="ml-auto text-[12px] text-muted tabnums">{formatClock(item.createdAt)}</span>
      </div>
      {item.outcomeReason && <p className="mt-1 text-[13px] text-muted">{item.outcomeReason}</p>}

      {item.status === "processing" && (
        <p className="mt-2 inline-flex items-center gap-1.5 text-[13px] text-muted"><Loader2 size={14} className="animate-spin" /> {t("call.transcribing")}</p>
      )}
      {item.status === "failed" && <p className="mt-2 text-[13px] text-danger">{t("call.failed")}</p>}

      {item.summary && (
        <div className="mt-2">
          {open ? <CallSummaryView s={item.summary} /> : <p className="text-[14px] leading-relaxed text-ink">{item.summary.brief}</p>}
          <div className="mt-2 flex flex-wrap items-center gap-1">
            <Button variant="ghost" size="sm" onClick={() => setOpen((o) => !o)}>{open ? t("call.collapse") : t("call.full")}</Button>
            <TranscriptButton callId={id} />
            {item.summary.followUp && !followUpDone && (
              <Button size="sm" variant="ghost" disabled={taskM.isPending} onClick={() => taskM.mutate()}>
                {t("call.followUp", { text: item.summary.followUp.text.toLowerCase(), n: item.summary.followUp.inDays })}
              </Button>
            )}
            {!item.outcome && (
              <Button size="sm" variant="secondary" onClick={() => setOutcome(true)}>
                {item.summary.suggestedOutcome
                  ? t("outcome.question", { o: outcomeLabel(item.summary.suggestedOutcome).toLowerCase() })
                  : t("common.outcome")}
              </Button>
            )}
          </div>
        </div>
      )}
      <OutcomeDialog phone={phone} callId={id} open={outcome} onOpenChange={setOutcome} />
    </div>
  );
}
