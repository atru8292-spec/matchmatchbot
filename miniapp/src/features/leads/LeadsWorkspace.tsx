import { useState } from "react";
import { TopActions } from "@/components/TopBar";
import { PageHeader } from "@/components/PageHeader";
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
export function LeadsWorkspace({ openPhone, onOpen, onClose, userName, onNewLead, onAccount }: {
  openPhone: string | null; onOpen: (phone: string) => void; onClose: () => void; userName: string | null;
  onNewLead: () => void; onAccount: () => void;
}) {
  const t = useT();
  const [mode, setModeState] = useState<Mode>(readMode);
  const setMode = (m: Mode) => { setModeState(m); try { localStorage.setItem(KEY, m); } catch { /* приватный режим */ } };

  // шапка как на других страницах: «Лиды» и вкладки-виды (2026-11-27)
  const header = (
    <PageHeader<Mode> bleed title={t("nav.leads")}
                      tabs={[{ id: "inbox", label: t("ws.inbox") }, { id: "table", label: t("ws.table") }, { id: "board", label: t("ws.board") }]}
                      tab={mode} onTab={setMode}
                      actions={<TopActions onNewLead={onNewLead} onAccount={onAccount} userName={userName} />} />
  );

  if (mode === "inbox") {
    return (
      <div className="flex h-full flex-col">
        {header}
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
      {header}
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
