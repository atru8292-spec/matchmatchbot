import { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import type { TabId } from "@/components/TabBar";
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
import { EmptyState } from "@/components/ui/EmptyState";
import { MousePointerClick } from "lucide-react";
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
  return <Crm userName={!isTelegram && me.data?.viaPassword ? me.data.firstName : null} />;
}

function Crm({ userName }: { userName: string | null }) {
  const [tab, setTab] = useState<TabId>("leads");
  const [openPhone, setOpenPhone] = useState<string | null>(null);
  const desktop = useMediaQuery(DESKTOP);

  useEffect(() => {
    initTelegram(); // принудительная init SDK (в dev тихо уходит в fallback)
    applyColorScheme();
  }, []);

  // Открыть лида: на компьютере — справа от списка (и перейти в «Лиды», если звали из статистики)
  const openLead = (phone: string) => {
    setOpenPhone(phone);
    if (desktop) setTab("leads");
  };

  // Телефон: карточка лида — поверх всего, на весь экран (push/back).
  if (openPhone && !desktop) {
    return <LeadCard phone={openPhone} onBack={() => setOpenPhone(null)} />;
  }

  const leadsDesktop = desktop && tab === "leads";
  return (
    <AppShell active={tab} onTabChange={setTab} userName={userName} fullBleed={leadsDesktop}>
      {leadsDesktop ? (
        <div className="flex h-full">
          <div className="w-[400px] shrink-0 overflow-y-auto border-r border-line xl:w-[440px]">
            <LeadsScreen onOpenLead={openLead} selected={openPhone} />
          </div>
          <div className="min-w-0 flex-1">
            {openPhone ? (
              <LeadCard key={openPhone} phone={openPhone} embedded onBack={() => setOpenPhone(null)} />
            ) : (
              <div className="grid h-full place-items-center px-6">
                <EmptyState icon={<MousePointerClick size={26} />} title="Выбери лида слева"
                            description="Здесь откроются переписка, анкета и фото." />
              </div>
            )}
          </div>
        </div>
      ) : (
        <>
          {tab === "leads" && <LeadsScreen onOpenLead={openLead} />}
          {tab === "clients" && <ClientsScreen />}
          {tab === "stats" && <StatsScreen onOpenLead={openLead} />}
          {tab === "event" && <EventScreen />}
          {tab === "schedule" && <ScheduleScreen />}
          {tab === "test" && <TestChatScreen />}
          {tab === "account" && userName && <AccountScreen name={userName} />}
        </>
      )}
    </AppShell>
  );
}
