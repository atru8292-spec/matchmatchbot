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
            "flex w-full items-center gap-3 rounded-control px-3 font-medium transition-colors duration-150 ease-standard",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
            small ? "h-9 text-[14px]" : "h-10 text-[15px]",
            on ? "bg-elevated text-ink" : "text-muted hover:bg-elevated hover:text-ink",
          )}
        >
          <Icon size={small ? 17 : 19} strokeWidth={on ? 2.2 : 1.8} className={on ? "text-primary" : undefined} />
          <span className="flex-1 text-left">{label ?? t(labelKey)}</span>
          {id === "bot" && paused.data !== undefined && (
            <span className={cn("text-[12px]", paused.data ? "text-danger" : "text-success")}>
              {paused.data ? t("nav.botPausedShort") : t("nav.botRunning")}
            </span>
          )}
        </button>
      </li>
    );
  };
  return (
    <nav className={cn("w-[220px] shrink-0 flex-col border-r border-line bg-surface", className)}>
      <p className="flex h-14 items-center gap-1 border-b border-line px-5 font-display text-[15px] font-semibold tracking-tight text-ink">
        MatchMatch <span className="font-medium text-muted">CRM</span>
      </p>
      <ul className="space-y-0.5 px-3 pt-3">{MAIN.map((t) => item(t))}</ul>
      <ul className="mt-6 space-y-0.5 border-t border-line px-3 pt-4">{SECONDARY.map((t) => item(t, true))}</ul>
    </nav>
  );
}
