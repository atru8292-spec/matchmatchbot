import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import { Sidebar } from "./Sidebar";
import { TabBar } from "./TabBar";
import type { TabId } from "./nav";

interface Props {
  active: TabId;
  onTabChange: (id: TabId) => void;
  userName?: string | null;   // вошла по паролю (браузер) — раздел «Аккаунт»
  fullBleed?: boolean;        // экран сам раскладывает колонки со своей прокруткой (лиды на компьютере)
  children: ReactNode;
}

// Каркас. Телефон: контент и нижнее меню. Компьютер (≥1024): меню слева, контент справа;
// обычные экраны — колонкой до 720px слева (не по центру с пустотой), лиды — на всю ширину.
export function AppShell({ active, onTabChange, userName, fullBleed, children }: Props) {
  return (
    <div className="flex h-full bg-paper">
      <Sidebar className="hidden lg:flex" active={active} onChange={onTabChange} userName={userName} />
      <div className="flex min-w-0 flex-1 flex-col">
        <main className={cn("flex-1 overscroll-contain", fullBleed ? "overflow-hidden" : "overflow-y-auto")}>
          {fullBleed ? children : <div className="mx-auto w-full max-w-lg lg:mx-0 lg:max-w-[720px] lg:px-4 lg:py-2">{children}</div>}
        </main>
        <TabBar className="lg:hidden" active={active} onChange={onTabChange} />
      </div>
    </div>
  );
}
