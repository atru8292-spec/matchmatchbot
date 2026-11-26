import { ChevronRight, Languages } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { cn } from "@/lib/cn";
import { fetchBotPaused } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { LangSwitch } from "@/components/LangSwitch";
import { ACCOUNT, MAIN, PHONE_MAIN, SECONDARY, type NavItem, type TabId } from "@/components/nav";

// «Ещё» на телефоне: всё, что нужно не каждый день. Внизу — язык интерфейса RU | EN.
export function MoreScreen({ onOpen, userName }: { onOpen: (t: TabId) => void; userName?: string | null }) {
  const t = useT();
  const paused = useQuery({ queryKey: ["botPaused"], queryFn: fetchBotPaused });
  const base: NavItem[] = [...MAIN.filter((n) => !PHONE_MAIN.includes(n.id)), ...SECONDARY];
  const items = userName ? [...base, { ...ACCOUNT, label: t("nav.accountOf", { name: userName }) }] : base;
  return (
    <div className="px-4 py-4">
      <h1 className="text-xl text-ink">{t("nav.more")}</h1>
      <ul className="mt-4 divide-y divide-line rounded-card border border-line bg-surface">
        {items.map(({ id, labelKey, label, icon: Icon }) => (
          <li key={id}>
            <button onClick={() => onOpen(id)}
                    className="flex h-13 w-full items-center gap-3 px-4 py-3.5 text-left hover:bg-elevated focus-visible:bg-elevated focus-visible:outline-none">
              <Icon size={19} className="text-muted" />
              <span className="flex-1 text-[15px] text-ink">{label ?? t(labelKey)}</span>
              {id === "bot" && paused.data !== undefined && (
                <span className={cn("text-[13px]", paused.data ? "text-danger" : "text-success")}>
                  {paused.data ? t("nav.botPaused") : t("nav.botRunning")}
                </span>
              )}
              <ChevronRight size={18} className="text-muted" />
            </button>
          </li>
        ))}
      </ul>
      <div className="mt-4 flex items-center gap-3 rounded-card border border-line bg-surface px-4 py-2.5">
        <Languages size={19} className="text-muted" />
        <span className="flex-1 text-[15px] text-ink">{t("lang.label")}</span>
        <LangSwitch />
      </div>
    </div>
  );
}
