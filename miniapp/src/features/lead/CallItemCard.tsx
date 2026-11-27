import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { addTask } from "@/lib/api";
import { ChevronDown, ChevronUp, Loader2, Phone } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { formatClock, dueInDaysCdmx } from "@/lib/format";
import { useT } from "@/lib/i18n";
import type { CallOutcome, TimelineItem } from "@/lib/types";
import { CallSummaryView, OUTCOME_TONE, OutcomeDialog, TranscriptButton, outcomeLabel } from "@/features/calls/callUi";

type CallItem = Extract<TimelineItem, { kind: "call" }>;

// Созвон в ленте карточки: итог, кратко о разговоре; по нажатию — весь разбор и расшифровка.
export function CallItemCard({ item, phone, hasTask }: { item: CallItem; phone: string; hasTask?: boolean }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [outcome, setOutcome] = useState(false);
  const [followUpDone, setFollowUpDone] = useState(false);
  // задача из разбора уже есть в ленте (создали тут, раньше или другой человек): второй раз не предлагаем
  const done = followUpDone || Boolean(hasTask);
  const [preset, setPreset] = useState<CallOutcome | null>(null);
  const qc = useQueryClient();
  const taskM = useMutation({
    mutationFn: () => {
      const f = item.summary!.followUp!;
      return addTask(phone, { title: f.text, dueAt: dueInDaysCdmx(f.inDays) });
    },
    onSuccess: () => { setFollowUpDone(true); qc.invalidateQueries({ queryKey: ["lead", phone] }); qc.invalidateQueries({ queryKey: ["tasks"] }); },
  });
  const id = Number(item.id.replace(/\D/g, ""));
  const minutes = item.durationSec ? Math.round(item.durationSec / 60) : null;
  return (
    <div className="rounded-card border border-line bg-surface px-3.5 py-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Phone size={14} className="text-primary" />
        <span className="text-[14px] font-semibold text-ink">{t("common.call")}{minutes ? `, ${t("unit.min", { n: minutes })}` : ""}</span>
        {item.createdBy && <span className="text-[13px] text-muted">{item.createdBy}</span>}
        {item.outcome && (
          <span className={cn("rounded-md px-2 py-0.5 text-[12px] font-semibold", OUTCOME_TONE[item.outcome])}>
            {outcomeLabel(item.outcome)}
          </span>
        )}
        <span className="ml-auto text-[12px] text-muted tabnums">{formatClock(item.createdAt)}</span>
      </div>
      {item.outcomeReason && <p className="mt-1 text-[13px] text-muted">{item.outcomeReason}</p>}

      {item.status === "processing" && (
        <p className="mt-2 inline-flex items-center gap-1.5 text-[13px] text-muted"><Loader2 size={14} className="animate-spin" /> {t("call.transcribing")}</p>
      )}
      {item.status === "failed" && (
        <div className="mt-2 flex flex-wrap items-center gap-3 text-[13px]">
          <span className="text-danger">{t("call.failed")}</span>
          {item.hasTranscript && <TranscriptButton callId={id} link />}
        </div>
      )}

      {item.summary && (
        <div className="mt-2 space-y-2.5">
          {open ? <CallSummaryView s={item.summary} /> : <p className="text-[14px] leading-relaxed text-ink">{item.summary.brief}</p>}
          <div className="flex flex-wrap items-center gap-2">
            {/* полный разбор: о нём, кого ищет, вопросы, цена, договорённости — кнопкой, чтобы было видно, что раскрывается */}
            <Button size="sm" variant="secondary" aria-expanded={open}
                    icon={open ? <ChevronUp size={15} /> : <ChevronDown size={15} />} onClick={() => setOpen((o) => !o)}>
              {open ? t("call.summaryHide") : t("call.summaryLink")}
            </Button>
            <TranscriptButton callId={id} link />
          </div>
          {!item.outcome && (
            <div className="flex flex-wrap items-center gap-2 border-t border-line pt-2.5">
              {item.summary.suggestedOutcome ? (
                <>
                  <span className="text-[14px] text-ink">{t("call.likely", { o: outcomeLabel(item.summary.suggestedOutcome).toLowerCase() })}</span>
                  <Button size="sm" onClick={() => { setPreset(item.summary!.suggestedOutcome); setOutcome(true); }}>{t("call.mark", { o: outcomeLabel(item.summary.suggestedOutcome).toLowerCase() })}</Button>
                  <Button size="sm" variant="ghost" onClick={() => { setPreset(null); setOutcome(true); }}>{t("call.otherOutcome")}</Button>
                </>
              ) : (
                <Button size="sm" onClick={() => { setPreset(null); setOutcome(true); }}>{t("call.markOutcome")}</Button>
              )}
            </div>
          )}
          {item.summary.followUp && !done && (
            <div className="flex flex-wrap items-center gap-2 border-t border-line pt-2.5">
              <span className="min-w-0 flex-1 text-[14px] text-ink">
                {t("call.suggestTask", { text: item.summary.followUp.text, n: item.summary.followUp.inDays })}
              </span>
              <Button size="sm" variant="secondary" disabled={taskM.isPending} onClick={() => taskM.mutate()}>{t("call.create")}</Button>
            </div>
          )}
        </div>
      )}
      <OutcomeDialog phone={phone} callId={id} open={outcome} onOpenChange={setOutcome} preset={preset}
                     followUp={done ? null : item.summary?.followUp ?? null} onTask={() => setFollowUpDone(true)} />
    </div>
  );
}
