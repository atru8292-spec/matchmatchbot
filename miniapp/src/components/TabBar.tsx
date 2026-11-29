import { cn } from "@/lib/cn";
import { useT } from "@/lib/i18n";
import { isSecondary, MAIN, MORE, PHONE_MAIN, type TabId } from "./nav";

export type { TabId } from "./nav";

interface Props {
  active: TabId;
  onChange: (id: TabId) => void;
  className?: string;
}

// Нижнее меню телефона: Сегодня, Лиды, Созвоны, Задачи, Ещё. Остальное — внутри «Ещё».
export function TabBar({ active, onChange, className }: Props) {
  const t = useT();
  return (
    <nav className={cn("shrink-0 border-t border-line bg-surface", className)}
         style={{ paddingBottom: "env(safe-area-inset-bottom)" }}>
      <ul className="mx-auto flex max-w-lg">
        {[...MAIN.filter((t) => PHONE_MAIN.includes(t.id)), MORE].map(({ id, labelKey, icon: Icon }) => {
          const on = id === active || (id === "more" && isSecondary(active));
          return (
            <li key={id} className="flex-1">
              <button
                onClick={() => onChange(id)}
                data-tour={`nav-${id}`}
                aria-current={on ? "page" : undefined}
                className={cn(
                  "flex h-14 w-full flex-col items-center justify-center gap-0.5 transition-colors duration-150 ease-standard",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40",
                  on ? "text-ink" : "text-muted hover:text-ink",
                )}
              >
                {/* активный раздел — тёмная таблетка под иконкой (как меню на компьютере) */}
                <span className={cn("grid h-7 w-11 place-items-center rounded-control transition-colors duration-150 ease-standard",
                                    on ? "bg-rail text-on-rail" : "")}>
                  <Icon size={20} strokeWidth={on ? 2.2 : 1.8} />
                </span>
                <span className="text-[12px] font-medium">{t(labelKey)}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
