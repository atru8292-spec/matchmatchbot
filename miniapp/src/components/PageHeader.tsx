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
    <header className={cn("border-b border-line bg-paper px-4", bleed ? "lg:px-5" : "lg:px-0", tabs ? "pt-4" : "py-4", className)}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h1 className="font-display text-[22px] font-semibold leading-tight text-ink">{title}</h1>
        {count != null && <span className="text-[15px] text-muted tabnums">{count}</span>}
        {actions && <div className="ml-auto flex items-center gap-2">{actions}</div>}
      </div>
      {sub && <div className="mt-1 text-[14px] text-muted">{sub}</div>}
      {tabs && (
        <nav className="-mb-px mt-3 flex gap-5 overflow-x-auto" role="tablist">
          {tabs.map((x) => {
            const on = x.id === tab;
            return (
              <button key={x.id} role="tab" aria-selected={on} onClick={() => onTab?.(x.id)}
                      className={cn("flex shrink-0 items-center gap-1.5 border-b-2 pb-2.5 text-[14px] font-medium transition-colors duration-150 ease-standard",
                                    on ? "border-ink text-ink" : "border-transparent text-muted hover:text-ink")}>
                {x.label}
                {x.count != null && (
                  <span className={cn("rounded-full px-1.5 text-[12px] font-semibold tabnums",
                                      x.alert && x.count > 0 ? "bg-danger text-paper" : "bg-elevated text-muted")}>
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
