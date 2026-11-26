import { cn } from "@/lib/cn";
import { ACCOUNT_TAB, TABS, type TabId } from "./TabBar";

interface Props {
  active: TabId;
  onChange: (id: TabId) => void;
  userName?: string | null;   // вошла по паролю — внизу её имя (→ «Аккаунт»)
  className?: string;
}

// Меню слева на компьютере (≥1024px). Тот же набор разделов, что в нижнем таб-баре телефона.
export function Sidebar({ active, onChange, userName, className }: Props) {
  return (
    <nav className={cn("w-[228px] shrink-0 flex-col border-r border-line bg-surface", className)}>
      <p className="px-5 pb-6 pt-6 font-display text-[15px] font-semibold tracking-tight text-ink">
        MatchMatch <span className="font-medium text-muted">CRM</span>
      </p>
      <ul className="flex-1 space-y-0.5 px-3">
        {TABS.map(({ id, label, icon: Icon }) => {
          const on = id === active;
          return (
            <li key={id}>
              <button
                onClick={() => onChange(id)}
                aria-current={on ? "page" : undefined}
                className={cn(
                  "flex h-10 w-full items-center gap-3 rounded-control px-3 text-[14px] font-medium",
                  "transition-colors duration-150 ease-standard",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
                  on ? "bg-elevated text-primary" : "text-muted hover:bg-elevated hover:text-ink",
                )}
              >
                <Icon size={18} strokeWidth={on ? 2.2 : 1.8} />
                {label}
              </button>
            </li>
          );
        })}
      </ul>
      {userName && (
        <div className="border-t border-line p-3">
          <button
            onClick={() => onChange(ACCOUNT_TAB.id)}
            aria-current={active === "account" ? "page" : undefined}
            className={cn(
              "flex h-11 w-full items-center gap-3 rounded-control px-3 text-left",
              "transition-colors duration-150 ease-standard hover:bg-elevated",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
              active === "account" && "bg-elevated",
            )}
          >
            <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-primary text-[12px] font-semibold text-on-primary">
              {userName.slice(0, 1)}
            </span>
            <span className="min-w-0 flex-1 truncate text-[14px] font-medium text-ink">{userName}</span>
          </button>
        </div>
      )}
    </nav>
  );
}
