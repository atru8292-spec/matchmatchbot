import { useState } from "react";
import { cn } from "@/lib/cn";
import { useT } from "@/lib/i18n";
import { LeadCard } from "@/features/lead/LeadCard";
import { LeadsScreen } from "./LeadsScreen";
import { LeadsTable } from "./LeadsTable";
import { PipelineBoard } from "./PipelineBoard";

type Mode = "inbox" | "table" | "board";
const KEY = "mm_crm_leads_mode";
const readMode = (): Mode => {
  try { const v = localStorage.getItem(KEY); return v === "table" || v === "board" ? v : "inbox"; } catch { return "inbox"; }
};

// «Лиды» на компьютере: входящие (список и переписка рядом), таблица или воронка.
// В таблице и воронке лид открывается панелью справа — со страницы уходить не нужно.
export function LeadsWorkspace({ openPhone, onOpen, onClose, userName }: {
  openPhone: string | null; onOpen: (phone: string) => void; onClose: () => void; userName: string | null;
}) {
  const t = useT();
  const [mode, setModeState] = useState<Mode>(readMode);
  const setMode = (m: Mode) => { setModeState(m); try { localStorage.setItem(KEY, m); } catch { /* приватный режим */ } };

  const switcher = (
    <div role="tablist" className="flex gap-1 rounded-control bg-elevated p-1">
      {([["inbox", "ws.inbox"], ["table", "ws.table"], ["board", "ws.board"]] as const).map(([m, labelKey]) => (
        <button key={m} role="tab" aria-selected={mode === m} onClick={() => setMode(m)}
                className={cn("h-8 rounded-[0.5rem] px-3.5 text-[13px] font-medium transition-colors duration-150 ease-standard",
                              mode === m ? "bg-surface text-ink shadow-soft" : "text-muted hover:text-ink")}>
          {t(labelKey)}
        </button>
      ))}
    </div>
  );

  if (mode === "inbox") {
    return (
      <div className="flex h-full flex-col">
        <div className="flex items-center gap-4 border-b border-line px-5 py-2.5">{switcher}</div>
        <div className="flex min-h-0 flex-1">
          <div className="w-[360px] shrink-0 overflow-y-auto border-r border-line 2xl:w-[400px]">
            <LeadsScreen onOpenLead={onOpen} selected={openPhone} hideTitle />
          </div>
          <div className="min-w-0 flex-1">
            {openPhone ? <LeadCard key={openPhone} phone={openPhone} embedded onBack={onClose} />
              : <div className="grid h-full place-items-center"><p className="text-[15px] text-muted">{t("ws.pick")}</p></div>}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="relative flex h-full flex-col">
      <div className="flex items-center gap-4 border-b border-line px-5 py-2.5">
        <h1 className="text-xl text-ink">{t("nav.leads")}</h1>
        {switcher}
      </div>
      <div className="min-h-0 flex-1">
        {mode === "table" ? <LeadsTable onOpen={onOpen} selected={openPhone} userName={userName} />
          : <PipelineBoard onOpen={onOpen} selected={openPhone} />}
      </div>
      {openPhone && (
        <aside className="absolute inset-y-0 right-0 z-20 flex w-[min(520px,92%)] flex-col border-l border-line bg-paper shadow-lift">
          <LeadCard key={openPhone} phone={openPhone} embedded compact onBack={onClose} />
        </aside>
      )}
    </div>
  );
}
