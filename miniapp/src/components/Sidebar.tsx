import { useQuery } from "@tanstack/react-query";
import { cn } from "@/lib/cn";
import { fetchBotPaused } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { MAIN, SECONDARY, type NavItem, type TabId } from "./nav";

interface Props {
  active: TabId;
  onChange: (id: TabId) => void;
  className?: string;
}

// Боковое меню компьютера: главные разделы сверху, остальное ниже мельче; у «Бот» — работает ли он.
// Язык и аккаунт — в верхней панели (2026-11-27, владелица: «язык переключать сверху»).
export function Sidebar({ active, onChange, className }: Props) {
  const t = useT();
  const paused = useQuery({ queryKey: ["botPaused"], queryFn: fetchBotPaused, refetchInterval: 60_000 });
  const item = ({ id, labelKey, label, icon: Icon }: NavItem, small?: boolean) => {
    const on = id === active;
    return (
      <li key={id}>
        <button
          onClick={() => onChange(id)}
          aria-current={on ? "page" : undefined}
          className={cn(
            "flex w-full items-center gap-3 rounded-full px-3.5 font-medium transition-colors duration-150 ease-standard",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-on-rail/50",
            small ? "h-9 text-[14px]" : "h-11 text-[15px]",
            on ? "bg-surface text-ink" : "text-on-rail/70 hover:bg-on-rail/10 hover:text-on-rail",
          )}
        >
          <Icon size={small ? 17 : 19} strokeWidth={on ? 2.2 : 1.8} className={on ? "text-primary" : undefined} />
          <span className="flex-1 text-left">{label ?? t(labelKey)}</span>
          {id === "bot" && paused.data !== undefined && (
            <span className={cn("rounded-full px-2 text-[11px] font-semibold",
                                paused.data ? "bg-danger-bg text-danger" : "bg-success-bg text-success")}>
              {paused.data ? t("nav.botPausedShort") : t("nav.botRunning")}
            </span>
          )}
        </button>
      </li>
    );
  };
  return (
    <nav className={cn("w-[228px] shrink-0 flex-col rounded-panel bg-rail py-4", className)}>
      <p className="flex items-baseline gap-1.5 px-6 pb-6 pt-2 font-display text-[18px] font-bold tracking-tight text-on-rail">
        MatchMatch <span className="text-[13px] font-medium text-on-rail/55">CRM</span>
      </p>
      <ul className="space-y-1 px-3">{MAIN.map((t) => item(t))}</ul>
      <ul className="mt-auto space-y-0.5 px-3 pt-6">{SECONDARY.map((t) => item(t, true))}</ul>
    </nav>
  );
}
