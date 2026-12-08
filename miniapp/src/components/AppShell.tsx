import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import { IS_DEMO } from "@/lib/mock";
import { Sidebar } from "./Sidebar";
import { TabBar } from "./TabBar";
import { TopBar } from "./TopBar";
import type { TabId } from "./nav";

interface Props {
  active: TabId;
  onTabChange: (id: TabId) => void;
  userName?: string | null;   // вошла по паролю (браузер) — раздел «Аккаунт»
  fullBleed?: boolean;        // экран сам раскладывает колонки со своей прокруткой (лиды на компьютере)
  wide?: boolean;             // широкий экран (отчёт): до 1100px
  onOpenLead: (phone: string) => void;   // поиск в верхней панели
  onNewLead: () => void;                 // «+ Лид»
  children: ReactNode;
}

// Каркас. Телефон: контент и нижнее меню. Компьютер (≥1024): меню слева, контент справа;
// обычные экраны — колонкой до 720px слева (не по центру с пустотой), лиды — на всю ширину.
export function AppShell({ active, onTabChange, userName, fullBleed, wide, onOpenLead, onNewLead, children }: Props) {
  return (
    // компьютер: мятная подложка, тёмное меню и белая скруглённая панель (редизайн 2026-11-27, референсы владелицы)
    <div className="flex h-full bg-desk lg:gap-3 lg:p-3">
      <Sidebar className="hidden lg:flex" active={active} onChange={onTabChange} userName={userName} />
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden bg-paper lg:rounded-panel lg:shadow-soft">
        {IS_DEMO && (
          <div className="border-b border-line bg-accent-bg/60 px-4 py-1 text-[12px] text-ink lg:px-6">
            Пример CRM с выдуманными лидами: нажимать можно все, ничего не сохраняется и никому не уходит.{" "}
            <a href="/app/" className="font-medium underline underline-offset-2">Настоящая CRM</a>
          </div>
        )}
        {/* на «Лидах» свой поиск в списке: второй сверху путал (UX-ревью 2026-11-27) */}
        {/* «Лиды» на компьютере: «+ Лид» и язык в строке заголовка, отдельная верхняя строка не нужна */}
        <TopBar onOpenLead={onOpenLead} onNewLead={onNewLead} userName={userName} onAccount={() => onTabChange("account")}
                hideSearch={active === "leads"} hideNew={active === "deals" || active === "tasks"} className={active === "leads" && fullBleed ? "lg:hidden" : undefined} />
        <main className={cn("flex-1 overscroll-contain", fullBleed ? "overflow-hidden" : "overflow-y-auto")}>
          {fullBleed ? children : (
            <div className={cn("mx-auto w-full max-w-lg lg:mx-0 lg:px-6 lg:py-1", wide ? "lg:max-w-[1100px]" : "lg:max-w-[720px]")}>{children}</div>
          )}
        </main>
        <TabBar className="lg:hidden" active={active} onChange={onTabChange} userName={userName} />
      </div>
    </div>
  );
}
