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
    <header className={cn("bg-paper px-4 pb-2 pt-4 lg:pt-3", bleed ? "lg:px-6" : "lg:px-0", className)}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h1 className="order-1 font-display text-[24px] font-bold leading-tight tracking-tight text-ink">{title}</h1>
        {count != null && <span className="order-1 text-[15px] text-muted tabnums">{count}</span>}
        {actions && <div className="order-2 ml-auto flex items-center gap-2 lg:order-3">{actions}</div>}
        {tabs && (
          // телефон: вкладки отдельной строкой; компьютер: в строке заголовка
          <nav className="order-3 -mb-px flex basis-full gap-1 overflow-x-auto border-b border-line lg:order-2 lg:ml-4 lg:basis-auto lg:border-b-0" role="tablist">
            {tabs.map((x) => {
              const on = x.id === tab;
              return (
                <button key={x.id} role="tab" aria-selected={on} onClick={() => onTab?.(x.id)}
                        className={cn("relative flex h-9 shrink-0 items-center gap-1.5 px-2.5 text-[14px] font-medium transition-colors duration-150 ease-standard",
                                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
                                      on ? "text-ink" : "text-muted hover:text-ink")}>
                  {x.label}
                  {x.count != null && (
                    <span className={cn("text-[13px] font-semibold tabnums", x.alert && x.count > 0 ? "text-danger" : "text-muted")}>
                      {x.count}
                    </span>
                  )}
                  {on && <span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-primary" />}
                </button>
              );
            })}
          </nav>
        )}
      </div>
      {sub && <div className="mt-1 text-[14px] text-muted">{sub}</div>}
    </header>
  );
}
