import { cn } from "@/lib/cn";
import { useT } from "@/lib/i18n";
import { useToday, useTodayWho } from "@/features/today/useToday";
import { isSecondary, MAIN, MORE, PHONE_MAIN, type TabId } from "./nav";

export type { TabId } from "./nav";

interface Props {
  active: TabId;
  onChange: (id: TabId) => void;
  className?: string;
  userName?: string | null;
}

// Нижнее меню телефона: Сегодня, Все люди, Лиды, Созвоны, Ещё. Остальное (и Задачи) — внутри «Ещё».
// На «Сегодня» цифра: сколько ждут человека (ответить, итог созвона, Instagram), как на экране «Мои/Все».
export function TabBar({ active, onChange, className, userName }: Props) {
  const t = useT();
  const urgent = useToday(useTodayWho(userName)).urgent;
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
                <span className={cn("relative grid h-7 w-11 place-items-center rounded-control transition-colors duration-150 ease-standard",
                                    on ? "bg-rail text-on-rail" : "")}>
                  <Icon size={20} strokeWidth={on ? 2.2 : 1.8} />
                  {id === "today" && urgent > 0 && <Badge n={urgent} label={t("nav.waitingN", { n: urgent })} />}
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

// Цифра «ждут человека» на значке «Сегодня»
export function Badge({ n, label, className }: { n: number; label: string; className?: string }) {
  return (
    <span aria-label={label} title={label}
          className={cn("absolute -right-1 -top-1 grid h-[18px] min-w-[18px] place-items-center rounded-full bg-danger px-1 text-[11px] font-semibold leading-none text-paper tabnums", className)}>
      {n > 99 ? "99+" : n}
    </span>
  );
}
