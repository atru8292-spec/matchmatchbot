import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

export interface PageTab<T extends string> { id: T; label: string; count?: number; alert?: boolean }

// Шапка страницы, одна на всех: заголовок (+ число), справа кнопки, ниже вкладки-виды.
// Как в HubSpot/Pipedrive: «что это за страница, сколько тут, что можно сделать» — одной строкой.
export function PageHeader<T extends string>({ title, count, sub, actions, tabs, tab, onTab, className, bleed }: {
  title: string;
  count?: number | null;
  sub?: ReactNode;
  actions?: ReactNode;
  tabs?: PageTab<T>[];
  tab?: T;
  onTab?: (t: T) => void;
  className?: string;
  bleed?: boolean;   // экран во всю ширину (лиды на компьютере) — свой отступ слева
}) {
  return (
    <header className={cn("bg-paper px-4 pb-3 pt-5", bleed ? "lg:px-6" : "lg:px-0", className)}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h1 className="font-display text-[26px] font-bold leading-tight tracking-tight text-ink">{title}</h1>
        {count != null && <span className="text-[15px] text-muted tabnums">{count}</span>}
        {actions && <div className="ml-auto flex items-center gap-2">{actions}</div>}
      </div>
      {sub && <div className="mt-1 text-[14px] text-muted">{sub}</div>}
      {tabs && (
        <nav className="mt-3 flex gap-2 overflow-x-auto pb-0.5" role="tablist">
          {tabs.map((x) => {
            const on = x.id === tab;
            return (
              // вкладки-таблетки: активная тёмная (как в референсах), число в своём кружке
              <button key={x.id} role="tab" aria-selected={on} onClick={() => onTab?.(x.id)}
                      className={cn("flex h-9 shrink-0 items-center gap-2 rounded-full px-4 text-[14px] font-medium transition-colors duration-150 ease-standard",
                                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
                                    on ? "bg-rail text-on-rail" : "bg-surface text-muted ring-1 ring-inset ring-line hover:text-ink")}>
                {x.label}
                {x.count != null && (
                  <span className={cn("grid h-5 min-w-5 place-items-center rounded-full px-1.5 text-[12px] font-semibold tabnums",
                                      x.alert && x.count > 0 ? "bg-danger text-paper" : on ? "bg-on-rail/15 text-on-rail" : "bg-elevated text-muted")}>
                    {x.count}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      )}
    </header>
  );
}
