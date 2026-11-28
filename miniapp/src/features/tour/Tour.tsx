import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import type { TabId } from "@/components/nav";
import { useT, type Key } from "@/lib/i18n";

// Инструкция по CRM (владелица 2026-11-28: «чтобы когда только зашел человек, все ему показала на сайте»).
// Окно с шагами внизу экрана. Каждый шаг открывает свой раздел, и за окном виден настоящий экран.
// Первый вход в этом браузере: открывается само. Потом: кнопка «?» вверху (TopActions) или «Ещё».

type StepKey = "welcome" | "today" | "leads" | "card" | "calls" | "deals" | "tasks" | "event" | "stats"
  | "clients" | "links" | "bot" | "schedule" | "done";

export const STEPS: { tab: TabId; key: StepKey }[] = [
  { tab: "today", key: "welcome" },
  { tab: "today", key: "today" },
  { tab: "leads", key: "leads" },
  { tab: "leads", key: "card" },
  { tab: "calls", key: "calls" },
  { tab: "deals", key: "deals" },
  { tab: "tasks", key: "tasks" },
  { tab: "event", key: "event" },
  { tab: "stats", key: "stats" },
  { tab: "clients", key: "clients" },
  { tab: "links", key: "links" },
  { tab: "bot", key: "bot" },
  { tab: "schedule", key: "schedule" },
  { tab: "today", key: "done" },
];

const SEEN_KEY = "mm_crm_tour_v1";
const OPEN_EVENT = "mm:open-tour";

/** Видел ли человек инструкцию в этом браузере. Хранилище недоступно: считаем, что видел (не навязываем каждый раз). */
export function tourSeen(): boolean {
  try {
    return localStorage.getItem(SEEN_KEY) === "1";
  } catch {
    return true;
  }
}

function markSeen(): void {
  try {
    localStorage.setItem(SEEN_KEY, "1");
  } catch {
    /* приватный режим: просто не запомним */
  }
}

/** Открыть инструкцию с первого шага (кнопка «?» вверху, пункт в «Ещё»). */
export function openTour(): void {
  window.dispatchEvent(new Event(OPEN_EVENT));
}

/** Подписка на «открыть инструкцию» (слушает App). Колбэк может меняться на каждом рендере: держим свежий в ref. */
export function useTourOpener(onOpen: () => void): void {
  const cb = useRef(onOpen);
  cb.current = onOpen;
  useEffect(() => {
    const h = () => cb.current();
    window.addEventListener(OPEN_EVENT, h);
    return () => window.removeEventListener(OPEN_EVENT, h);
  }, []);
}

interface Props {
  step: number;
  onStep: (n: number) => void;
  onClose: () => void;
  left?: boolean;   // компьютер, справа открыт лид: окно слева, чтобы не закрывать поле ответа в карточке
}

export function Tour({ step, onStep, onClose, left }: Props) {
  const t = useT();
  const next = useRef<HTMLButtonElement>(null);
  const last = step === STEPS.length - 1;
  const s = STEPS[step];

  const close = () => {
    markSeen();
    onClose();
  };

  // фокус на «Дальше» при каждом шаге: с клавиатуры можно пройти Enter-ом
  useEffect(() => { next.current?.focus({ preventScroll: true }); }, [step]);

  useEffect(() => {
    // capture: Esc закрывает инструкцию, а не карточку лида под ней. Открыто окно Radix (data-state=open),
    // меню или список: Esc закрывает только их
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (document.querySelector("[role=dialog][data-state=open], [role=menu], [role=listbox]")) return;
      e.preventDefault();
      close();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  });

  if (!s) return null;
  return (
    <section
      role="dialog"
      aria-modal="false"
      aria-labelledby="tour-title"
      className={cn("fixed inset-x-3 bottom-[calc(env(safe-area-inset-bottom)+68px)] z-40 rounded-card border border-line bg-surface p-4 shadow-lift",
                    "lg:inset-x-auto lg:bottom-6 lg:p-5", left ? "lg:left-[264px] lg:w-[336px]" : "lg:right-6 lg:w-[400px]")}
    >
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-[13px] text-muted">{t("tour.step", { n: step + 1, total: STEPS.length })}</p>
          <h2 id="tour-title" className="mt-0.5 text-[17px] font-semibold text-ink">{t(`tour.${s.key}T` as Key)}</h2>
        </div>
        <button onClick={close} aria-label={t("tour.skip")} title={t("tour.skip")}
                className="-mr-1 -mt-1 grid h-9 w-9 shrink-0 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
          <X size={18} />
        </button>
      </div>
      <p className="mt-2 text-[15px] leading-relaxed text-ink">{t(`tour.${s.key}B` as Key)}</p>
      {/* сколько осталось: полоска по шагам */}
      <div className="mt-4 h-1 overflow-hidden rounded-full bg-line" aria-hidden>
        <div className="h-full rounded-full bg-primary transition-[width] duration-200 ease-standard"
             style={{ width: `${((step + 1) / STEPS.length) * 100}%` }} />
      </div>
      <div className="mt-4 flex items-center justify-end gap-2">
        {step > 0 && (
          <Button variant="ghost" size="sm" onClick={() => onStep(step - 1)}>{t("tour.prev")}</Button>
        )}
        <Button ref={next} size="sm" onClick={() => (last ? close() : onStep(step + 1))}>
          {last ? t("tour.finish") : t("tour.next")}
        </Button>
      </div>
    </section>
  );
}
