import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import { Sidebar } from "./Sidebar";
import { TabBar, type TabId } from "./TabBar";

interface Props {
  active: TabId;
  onTabChange: (id: TabId) => void;
  userName?: string | null;   // вошла по паролю (браузер) — раздел «Аккаунт»
  fullBleed?: boolean;        // экран сам раскладывает колонки со своей прокруткой (лиды на компьютере)
  children: ReactNode;
}

// Каркас. Телефон: контент + нижний таб-бар (как в Telegram). Компьютер (≥1024): меню слева,
// контент справа; обычные экраны — колонкой до 768px, лиды — на всю ширину (fullBleed).
export function AppShell({ active, onTabChange, userName, fullBleed, children }: Props) {
  return (
    <div className="flex h-full bg-paper">
      <Sidebar className="hidden lg:flex" active={active} onChange={onTabChange} userName={userName} />
      <div className="flex min-w-0 flex-1 flex-col">
        <main className={cn("flex-1 overscroll-contain", fullBleed ? "overflow-hidden" : "overflow-y-auto")}>
          {fullBleed ? children : <div className="mx-auto w-full max-w-lg lg:max-w-3xl lg:py-4">{children}</div>}
        </main>
        <TabBar className="lg:hidden" active={active} onChange={onTabChange} showAccount={Boolean(userName)} />
      </div>
    </div>
  );
}
