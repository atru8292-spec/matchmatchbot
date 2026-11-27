import { CalendarClock, Hand, Hourglass, Star } from "lucide-react";
import { StageBadge } from "@/components/ui/StageBadge";
import { cn } from "@/lib/cn";
import {
  callWhen, escalateLabel, initials, profileLine, relativeTime, senderPrefix, waitedLabel, waitedTone,
} from "@/lib/format";
import { useT } from "@/lib/i18n";
import type { Lead } from "@/lib/types";

interface Props {
  lead: Lead;
  onOpen: (phone: string) => void;
  selected?: boolean;
}

const WAIT_TONE = {
  calm: "text-muted",
  warn: "text-accent-ink",
  late: "text-danger",
} as const;

// Строка лида: имя и анкета, справа сколько ждёт ответа (или когда писал); ниже последнее сообщение
// и только те пометки, что есть: этап, ведёт человек, созвон, почему бот передал.
export function LeadRow({ lead, onOpen, selected }: Props) {
  const t = useT();
  const name = lead.name || lead.whatsappName || t("common.noName");
  const profile = profileLine(lead);
  const call = lead.videocallAt && new Date(lead.videocallAt).getTime() > Date.now() ? callWhen(lead.videocallAt) : null;
  const reason = escalateLabel(lead.escalateReason);
  return (
    <button
      onClick={() => onOpen(lead.phone)}
      aria-current={selected ? "true" : undefined}
      className={cn(
        "flex w-full items-start gap-3 px-4 py-2.5 text-left transition-colors duration-150 ease-standard",
        "hover:bg-elevated focus-visible:bg-elevated focus-visible:outline-none",
        selected && "bg-elevated",
      )}
    >
      <span className="mt-0.5 grid h-10 w-10 shrink-0 place-items-center rounded-full bg-elevated font-display text-[13px] font-semibold text-muted">
        {initials(lead.name || lead.whatsappName, lead.phone)}
      </span>

      <span className="min-w-0 flex-1">
        <span className="flex items-baseline gap-2">
          <span className="min-w-0 flex-1 truncate">
            <span className="font-display text-[15px] font-semibold text-ink">{name}</span>
            {profile && <span className="ml-2 text-[13px] text-muted">{profile}</span>}
          </span>
          {lead.waitingSince ? (
            <span className={cn("shrink-0 text-[12px] font-semibold tabnums", WAIT_TONE[waitedTone(lead.waitingSince)])}>
              {waitedLabel(lead.waitingSince)}
            </span>
          ) : (
            <span className="shrink-0 text-[12px] text-muted tabnums">{relativeTime(lead.lastMessageAt)}</span>
          )}
        </span>

        <span className="mt-0.5 block truncate text-[14px] text-muted">
          {lead.lastMessagePreview ? (
            <>
              <span className="text-ink/60">{senderPrefix(lead.lastMessageDirection, lead.lastMessageSender)}</span>
              {lead.lastMessagePreview}
            </>
          ) : t("leads.noMessages")}
        </span>

        <span className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px]">
          <StageBadge stage={lead.funnelStage} label={lead.funnelStageLabel} />
          {reason && <span className="font-medium text-danger">{reason}</span>}
          {lead.redPendiente && (
            <span className="inline-flex items-center gap-1 font-medium text-accent-ink"><Hourglass size={12} /> {t("leads.redWait")}</span>
          )}
          {lead.mode === "manual" && !reason && (
            <span className="inline-flex items-center gap-1 text-muted"><Hand size={12} /> {t("leads.manual")}</span>
          )}
          {call && (
            <span className="inline-flex items-center gap-1 text-primary">
              <CalendarClock size={12} /> {call}{lead.videocallAssignee ? ` · ${lead.videocallAssignee}` : ""}
            </span>
          )}
          {lead.isClient && lead.funnelStage !== "client_agency" && (
            <span className="inline-flex items-center gap-1 text-accent-ink"><Star size={12} /> {t("leads.client")}</span>
          )}
        </span>
      </span>
    </button>
  );
}
