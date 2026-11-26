import { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { ALL_TABS, type TabId } from "@/components/nav";
import { CallsScreen } from "@/features/calls/CallsScreen";
import { MoreScreen } from "@/features/settings/MoreScreen";
import { BotScreen } from "@/features/settings/BotScreen";
import { LeadsScreen } from "@/features/leads/LeadsScreen";
import { LeadCard } from "@/features/lead/LeadCard";
import { ClientsScreen } from "@/features/clients/ClientsScreen";
import { StatsScreen } from "@/features/stats/StatsScreen";
import { EventScreen } from "@/features/event/EventScreen";
import { ScheduleScreen } from "@/features/schedule/ScheduleScreen";
import { TestChatScreen } from "@/features/testchat/TestChatScreen";
import { initTelegram, applyColorScheme } from "@/lib/telegram";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchMe, UNAUTHORIZED_EVENT } from "@/lib/api";
import { clearInvite, readInvite } from "@/lib/auth";
import { LoginScreen, SetPasswordScreen } from "@/features/auth/LoginScreen";
import { AccountScreen } from "@/features/auth/AccountScreen";
import { DESKTOP, useMediaQuery } from "@/lib/useMediaQuery";

// В браузере (не Telegram) — сначала вход по паролю (2026-11-26). Внутри Telegram — сразу CRM (initData).
export default function App() {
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
  return { tab: t && ALL_TABS.includes(t) ? t : "leads", lead: q.get("lead") };
}

function Crm({ userName, isTelegram }: { userName: string | null; isTelegram: boolean }) {
  const initial = isTelegram ? { tab: "leads" as TabId, lead: null } : readLocation();
  const [tab, setTabState] = useState<TabId>(initial.tab);
  const [openPhone, setOpenPhoneState] = useState<string | null>(initial.lead);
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
    if (t !== "leads") q.set("tab", t);
    if (lead) q.set("lead", lead);
    const url = window.location.pathname + (q.toString() ? `?${q}` : "");
    if (url !== window.location.pathname + window.location.search) history.pushState(null, "", url);
  };

  // Открыть лида: на компьютере — справа от списка (переходим в «Лиды»), на телефоне — на весь экран
  const openLead = (phone: string) => go(desktop ? "leads" : tab, phone);
  const closeLead = () => go(tab, null);
  const setTab = (t: TabId) => go(t, desktop && t === "leads" ? openPhone : null);

  if (openPhone && !desktop) {
    return <LeadCard phone={openPhone} onBack={closeLead} />;
  }

  const leadsDesktop = desktop && tab === "leads";
  return (
    <AppShell active={tab} onTabChange={setTab} userName={userName} fullBleed={leadsDesktop}>
      {leadsDesktop ? (
        <div className="flex h-full">
          <div className="w-[360px] shrink-0 overflow-y-auto border-r border-line 2xl:w-[400px]">
            <LeadsScreen onOpenLead={openLead} selected={openPhone} />
          </div>
          <div className="min-w-0 flex-1">
            {openPhone ? (
              <LeadCard key={openPhone} phone={openPhone} embedded onBack={closeLead} />
            ) : (
              <div className="grid h-full place-items-center"><p className="text-[15px] text-muted">Выбери лида</p></div>
            )}
          </div>
        </div>
      ) : (
        <>
          {tab === "leads" && <LeadsScreen onOpenLead={openLead} />}
          {tab === "calls" && <CallsScreen onOpenLead={openLead} />}
          {tab === "event" && <EventScreen />}
          {tab === "more" && <MoreScreen onOpen={setTab} userName={userName} />}
          {tab === "clients" && <ClientsScreen />}
          {tab === "stats" && <StatsScreen onOpenLead={openLead} />}
          {tab === "bot" && <BotScreen />}
          {tab === "schedule" && <ScheduleScreen />}
          {tab === "test" && <TestChatScreen />}
          {tab === "account" && userName && <AccountScreen name={userName} />}
        </>
      )}
    </AppShell>
  );
}
