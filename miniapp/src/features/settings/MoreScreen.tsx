import { ChevronRight } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { cn } from "@/lib/cn";
import { fetchBotPaused } from "@/lib/api";
import { ACCOUNT, MAIN, PHONE_MAIN, SECONDARY, type TabId } from "@/components/nav";

// «Ещё» на телефоне: всё, что нужно не каждый день.
export function MoreScreen({ onOpen, userName }: { onOpen: (t: TabId) => void; userName?: string | null }) {
  const paused = useQuery({ queryKey: ["botPaused"], queryFn: fetchBotPaused });
  const base = [...MAIN.filter((t) => !PHONE_MAIN.includes(t.id)), ...SECONDARY];
  const items = userName ? [...base, { ...ACCOUNT, label: `Аккаунт · ${userName}` }] : base;
  return (
    <div className="px-4 py-4">
      <h1 className="text-xl text-ink">Ещё</h1>
      <ul className="mt-4 divide-y divide-line rounded-card border border-line bg-surface">
        {items.map(({ id, label, icon: Icon }) => (
          <li key={id}>
            <button onClick={() => onOpen(id)}
                    className="flex h-13 w-full items-center gap-3 px-4 py-3.5 text-left hover:bg-elevated focus-visible:bg-elevated focus-visible:outline-none">
              <Icon size={19} className="text-muted" />
              <span className="flex-1 text-[15px] text-ink">{label}</span>
              {id === "bot" && paused.data !== undefined && (
                <span className={cn("text-[13px]", paused.data ? "text-danger" : "text-success")}>
                  {paused.data ? "на паузе" : "работает"}
                </span>
              )}
              <ChevronRight size={18} className="text-muted" />
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
