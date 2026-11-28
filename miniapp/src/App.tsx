import { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { ALL_TABS, type TabId } from "@/components/nav";
import { CallsScreen } from "@/features/calls/CallsScreen";
import { MoreScreen } from "@/features/settings/MoreScreen";
import { BotScreen } from "@/features/settings/BotScreen";
import { LeadsScreen } from "@/features/leads/LeadsScreen";
import { LeadsWorkspace } from "@/features/leads/LeadsWorkspace";
import { NewLeadDialog } from "@/features/leads/NewLeadDialog";
import { DealsScreen } from "@/features/deals/DealsScreen";
import { TodayScreen } from "@/features/today/TodayScreen";
import { TasksScreen } from "@/features/tasks/TasksScreen";
import { LeadCard } from "@/features/lead/LeadCard";
import { ClientsScreen } from "@/features/clients/ClientsScreen";
import { ReportsScreen } from "@/features/reports/ReportsScreen";
import { LinksScreen } from "@/features/links/LinksScreen";
import { EventScreen } from "@/features/event/EventScreen";
import { ScheduleScreen } from "@/features/schedule/ScheduleScreen";
import { initTelegram, applyColorScheme } from "@/lib/telegram";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchMe, UNAUTHORIZED_EVENT } from "@/lib/api";
import { clearInvite, readInvite } from "@/lib/auth";
import { LoginScreen, SetPasswordScreen } from "@/features/auth/LoginScreen";
import { AccountScreen } from "@/features/auth/AccountScreen";
import { DESKTOP, useMediaQuery } from "@/lib/useMediaQuery";
import { useLang } from "@/lib/i18n";

// В браузере (не Telegram) — сначала вход по паролю (2026-11-26). Внутри Telegram — сразу CRM (initData).
export default function App() {
  // смена языка RU/EN перерисовывает всё дерево (подписи из lib/format и т.п. читают язык при рендере)
  useLang();
  const isTelegram = initTelegram().isTelegram;
  const qc = useQueryClient();
  const [invite, setInvite] = useState(readInvite);
  const me = useQuery({ queryKey: ["me"], queryFn: fetchMe, retry: false, enabled: !isTelegram && !invite,
                        staleTime: Infinity });

  useEffect(() => {
    // только если были внутри: 401 на сам /me не должен перезапускать /me по кругу
    const onUnauth = () => {
      if (qc.getQueryState(["me"])?.status === "success") qc.resetQueries({ queryKey: ["me"] });
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauth);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauth);
  }, [qc]);

  const entered = () => {
    clearInvite();
    setInvite(null);
    qc.resetQueries();
  };

  if (!isTelegram) {
    if (invite) return <SetPasswordScreen invite={invite} onDone={entered} />;
    if (me.isLoading) return <div className="h-full bg-paper" />;
    if (me.isError) return <LoginScreen onLoggedIn={entered} />;
  }
  return <Crm isTelegram={isTelegram} userName={!isTelegram && me.data?.viaPassword ? me.data.firstName : null} />;
}

// Где мы: раздел и открытый лид. В браузере — в адресе (?tab=calls&lead=…): F5 не сбрасывает, «Назад»
// работает, ссылку на лида можно отправить. В Telegram адрес не трогаем (там свои параметры запуска).
function readLocation(): { tab: TabId; lead: string | null } {
  const q = new URLSearchParams(window.location.search);
  const t = q.get("tab") as TabId | null;
  return { tab: t && ALL_TABS.includes(t) ? t : "today", lead: q.get("lead") };
}

function Crm({ userName, isTelegram }: { userName: string | null; isTelegram: boolean }) {
  const initial = isTelegram ? { tab: "today" as TabId, lead: null } : readLocation();
  const [tab, setTabState] = useState<TabId>(initial.tab);
  const [openPhone, setOpenPhoneState] = useState<string | null>(initial.lead);
  const [newLead, setNewLead] = useState(false);
  const desktop = useMediaQuery(DESKTOP);

  useEffect(() => {
    initTelegram(); // принудительная init SDK (в dev тихо уходит в fallback)
    applyColorScheme();
  }, []);

  useEffect(() => {
    if (isTelegram) return;
    const onPop = () => { const l = readLocation(); setTabState(l.tab); setOpenPhoneState(l.lead); };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [isTelegram]);

  const go = (t: TabId, lead: string | null) => {
    setTabState(t);
    setOpenPhoneState(lead);
    if (isTelegram) return;
    const q = new URLSearchParams();
    if (t !== "today") q.set("tab", t);
    if (lead) q.set("lead", lead);
    const url = window.location.pathname + (q.toString() ? `?${q}` : "");
    if (url !== window.location.pathname + window.location.search) history.pushState(null, "", url);
  };

  // Открыть лида, не уходя со страницы: на компьютере — панелью справа поверх текущего раздела
  // (в «Лидах» — рядом со списком), на телефоне — на весь экран. Как превью записи в HubSpot/Luma.
  const openLead = (phone: string) => go(tab, phone);
  const closeLead = () => go(tab, null);
  const setTab = (t: TabId) => go(t, desktop && t === "leads" ? openPhone : null);

  if (openPhone && !desktop) {
    return <LeadCard phone={openPhone} onBack={closeLead} />;
  }

  const leadsDesktop = desktop && tab === "leads";
  const bleed = leadsDesktop || (desktop && tab === "deals");   // доски на всю ширину
  return (
    <AppShell active={tab} onTabChange={setTab} userName={userName} fullBleed={bleed} wide={["stats", "today", "event", "calls", "clients"].includes(tab)}
              onOpenLead={openLead} onNewLead={() => setNewLead(true)}>
      <NewLeadDialog open={newLead} onOpenChange={setNewLead} onOpenLead={openLead} />
      {desktop && !leadsDesktop && openPhone && <LeadDrawer phone={openPhone} onClose={closeLead} />}
      {leadsDesktop ? (
        <LeadsWorkspace openPhone={openPhone} onOpen={openLead} onClose={closeLead} userName={userName}
                        onNewLead={() => setNewLead(true)} onAccount={() => setTab("account")} />
      ) : (
        <>
          {tab === "today" && <TodayScreen onOpenLead={openLead} onTab={setTab} userName={userName} />}
          {tab === "tasks" && <TasksScreen onOpenLead={openLead} userName={userName} />}
          {tab === "leads" && <LeadsScreen onOpenLead={openLead} />}
          {tab === "calls" && <CallsScreen onOpenLead={openLead} />}
          {tab === "deals" && <DealsScreen onOpenLead={openLead} />}
          {tab === "event" && <EventScreen onOpenLead={openLead} />}
          {tab === "more" && <MoreScreen onOpen={setTab} userName={userName} />}
          {tab === "clients" && <ClientsScreen onOpenLead={openLead} />}
          {tab === "stats" && <ReportsScreen />}
          {tab === "links" && <LinksScreen />}
          {tab === "bot" && <BotScreen />}
          {tab === "schedule" && <ScheduleScreen />}
          {tab === "account" && userName && <AccountScreen name={userName} />}
        </>
      )}
    </AppShell>
  );
}

// Карточка лида панелью справа поверх раздела (компьютер). Клик мимо или Esc — закрыть.
function LeadDrawer({ phone, onClose }: { phone: string; onClose: () => void }) {
  useEffect(() => {
    // capture на window — раньше, чем окна/меню закроются сами по Esc: открыто окно или меню — закрывается
    // только оно, шторка остаётся (ревью 2026-11-27)
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (document.querySelector("[role=dialog], [role=menu], [role=listbox]")) return;
      onClose();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  return (
    <>
      <div className="fixed inset-0 z-30 bg-ink/20" onClick={onClose} aria-hidden />
      <aside className="fixed inset-y-0 right-0 z-30 flex w-[min(560px,92vw)] flex-col border-l border-line bg-paper shadow-lift">
        <LeadCard key={phone} phone={phone} embedded compact onBack={onClose} />
      </aside>
    </>
  );
}
