import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import type { TabId } from "@/components/nav";
import { cn } from "@/lib/cn";
import { useT, type Key } from "@/lib/i18n";
import { DESKTOP, useMediaQuery } from "@/lib/useMediaQuery";

// Инструкция по CRM (владелица 2026-11-28: «чтобы когда только зашел человек, все ему показала на сайте»;
// 2026-11-29: «подробнее показать карточку лида, как загружать созвон и как добавить лида самостоятельно»).
// Окно с шагами. Каждый шаг открывает свой раздел (шаги карточки открывают настоящего лида), а нужную кнопку
// обводит рамкой: элемент с data-tour="…". Если рамка попадает под окно, окно уходит наверх.
// Первый вход в этом браузере: открывается само. Потом: кнопка «?» вверху (TopActions) или «Ещё».

type StepKey = "welcome" | "today" | "leads" | "cardHead" | "cardMode" | "cardChat" | "cardSide" | "cardUpload"
  | "cardMenu" | "newLead" | "calls" | "deals" | "tasks" | "event" | "stats" | "clients" | "links" | "bot"
  | "schedule" | "done";

export interface TourStep {
  tab: TabId;
  key: StepKey;
  lead?: boolean;        // шаг про карточку: открыть лида
  cardTab?: "chat" | "profile";   // какую вкладку карточки показать (на узкой карточке «О нем» отдельной вкладкой)
  target?: string[];     // что обвести: первый видимый [data-tour=…] из списка
}

const nav = (tab: TabId): string[] => [`nav-${tab}`, "nav-more"];   // на телефоне редкие разделы в «Ещё»

export const STEPS: TourStep[] = [
  { tab: "today", key: "welcome" },
  { tab: "today", key: "today", target: nav("today") },
  { tab: "leads", key: "leads", target: nav("leads") },
  { tab: "leads", key: "cardHead", lead: true, cardTab: "chat", target: ["card-head"] },
  { tab: "leads", key: "cardMode", lead: true, cardTab: "chat", target: ["card-mode"] },
  { tab: "leads", key: "cardChat", lead: true, cardTab: "chat", target: ["composer"] },
  { tab: "leads", key: "cardSide", lead: true, cardTab: "profile", target: ["card-side", "card-tab-profile"] },
  { tab: "leads", key: "cardUpload", lead: true, cardTab: "profile", target: ["upload-rec", "card-tab-profile"] },
  { tab: "leads", key: "cardMenu", lead: true, cardTab: "chat", target: ["card-menu"] },
  { tab: "leads", key: "newLead", target: ["new-lead"] },
  { tab: "calls", key: "calls", target: nav("calls") },
  { tab: "deals", key: "deals", target: nav("deals") },
  { tab: "tasks", key: "tasks", target: nav("tasks") },
  { tab: "event", key: "event", target: nav("event") },
  { tab: "stats", key: "stats", target: nav("stats") },
  { tab: "clients", key: "clients", target: nav("clients") },
  { tab: "links", key: "links", target: nav("links") },
  { tab: "bot", key: "bot", target: nav("bot") },
  { tab: "schedule", key: "schedule", target: nav("schedule") },
  { tab: "today", key: "done", target: ["tour-help"] },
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

// Вкладка карточки лида по шагу инструкции. Карточка грузится позже шага: берет значение при появлении
// (useTourCardTab) и слушает смену. null: инструкция ничего не просит, вкладку выбирает человек.
const CARD_TAB_EVENT = "mm:tour-card-tab";
let wantedCardTab: "chat" | "profile" | null = null;

function setWantedCardTab(v: "chat" | "profile" | null): void {
  wantedCardTab = v;
  if (v) window.dispatchEvent(new Event(CARD_TAB_EVENT));
}

/** Для LeadCard: переключать вкладку, когда этого просит шаг инструкции. */
export function useTourCardTab(setTab: (t: "chat" | "profile") => void): void {
  const cb = useRef(setTab);
  cb.current = setTab;
  useEffect(() => {
    if (wantedCardTab) cb.current(wantedCardTab);
    const h = () => { if (wantedCardTab) cb.current(wantedCardTab); };
    window.addEventListener(CARD_TAB_EVENT, h);
    return () => window.removeEventListener(CARD_TAB_EVENT, h);
  }, []);
}

interface Box { top: number; left: number; width: number; height: number }

/** Первый видимый элемент из списка data-tour (у скрытого нулевой размер: меню телефона на компьютере и т.п.). */
function findTarget(names: string[] | undefined): HTMLElement | null {
  for (const n of names ?? []) {
    for (const el of document.querySelectorAll<HTMLElement>(`[data-tour="${n}"]`)) {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) return el;
    }
  }
  return null;
}

const same = (a: Box | null, b: Box | null) =>
  a === b || (!!a && !!b && a.top === b.top && a.left === b.left && a.width === b.width && a.height === b.height);

/** Рамка вокруг цели шага. Карточка лида грузится не сразу: ищем каждый кадр, пока шаг открыт. */
function useTargetBox(names: string[] | undefined, stepKey: string): Box | null {
  const [box, setBox] = useState<Box | null>(null);
  useEffect(() => {
    let raf = 0;
    let scrolled = false;
    const tick = () => {
      const el = findTarget(names);
      if (el && !scrolled) {
        // прокручиваем, только если кнопки совсем не видно: иначе на телефоне уезжает шапка карточки
        const r0 = el.getBoundingClientRect();
        if (r0.bottom < 0 || r0.top > window.innerHeight) el.scrollIntoView({ block: "center" });
        scrolled = true;
      }
      const r = el?.getBoundingClientRect();
      const next = r ? { top: Math.round(r.top), left: Math.round(r.left), width: Math.round(r.width), height: Math.round(r.height) } : null;
      setBox((prev) => (same(prev, next) ? prev : next));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stepKey]);
  return box;
}

const overlap = (a: Box, b: Box) =>
  a.left < b.left + b.width && b.left < a.left + a.width && a.top < b.top + b.height && b.top < a.top + a.height;

interface Props {
  step: number;
  onStep: (n: number) => void;
  onClose: () => void;
  left?: boolean;     // компьютер, справа открыт лид: окно слева, чтобы не закрывать карточку
  noTabBar?: boolean; // телефон, карточка лида на весь экран: нижнего меню нет
}

export function Tour({ step, onStep, onClose, left, noTabBar }: Props) {
  const t = useT();
  const desktop = useMediaQuery(DESKTOP);
  const next = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  const last = step === STEPS.length - 1;
  const s = STEPS[step];
  const box = useTargetBox(s?.target, s?.key ?? "");
  const [top, setTop] = useState(false);

  const close = () => {
    markSeen();
    setWantedCardTab(null);
    onClose();
  };

  // шаг про карточку: нужная вкладка («О нем» с созвоном и задачами или переписка)
  useEffect(() => { setWantedCardTab(s?.cardTab ?? null); }, [s?.cardTab, step]);
  useEffect(() => () => setWantedCardTab(null), []);

  // окно внизу закрыло бы обведенную кнопку: переносим наверх (считаем по месту внизу, без мигания)
  const bottomGap = desktop ? 24 : noTabBar ? 12 : 68;
  useLayoutEffect(() => {
    const h = panel.current?.offsetHeight ?? 0;
    const w = window.innerWidth;
    const width = desktop ? (left ? 336 : 400) : w - 24;
    const x = desktop ? (left ? 264 : w - 24 - width) : 12;
    const atBottom = { top: window.innerHeight - bottomGap - h, left: x, width, height: h };
    setTop(!!box && overlap(atBottom, { ...box, top: box.top - 6, height: box.height + 12 }));
  }, [box, desktop, left, bottomGap, step]);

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
    <>
      {box && (
        <div aria-hidden
             className="pointer-events-none fixed z-[41] rounded-control border-2 border-accent ring-4 ring-accent/30 transition-[top,left,width,height] duration-200 ease-standard motion-reduce:transition-none"
             style={{ top: box.top - 4, left: box.left - 4, width: box.width + 8, height: box.height + 8 }} />
      )}
      <section
        ref={panel}
        role="dialog"
        aria-modal="false"
        aria-labelledby="tour-title"
        // темное окно в цвет меню: заметно на любом экране (владелица 2026-11-29: «окошко контрастное»)
        className={cn("fixed inset-x-3 z-[42] rounded-card border border-on-rail/10 bg-rail p-4 text-on-rail shadow-lift",
                      "lg:inset-x-auto lg:p-5", left ? "lg:left-[264px] lg:w-[336px]" : "lg:right-6 lg:w-[400px]")}
        style={top ? { top: desktop ? 24 : 12 } : { bottom: desktop ? 24 : `calc(env(safe-area-inset-bottom) + ${bottomGap}px)` }}
      >
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <p className="text-[13px] text-on-rail/60">{t("tour.step", { n: step + 1, total: STEPS.length })}</p>
            <h2 id="tour-title" className="mt-0.5 text-[17px] font-semibold text-on-rail">{t(`tour.${s.key}T` as Key)}</h2>
          </div>
          <button onClick={close} aria-label={t("tour.skip")} title={t("tour.skip")}
                  className="-mr-1 -mt-1 grid h-9 w-9 shrink-0 place-items-center rounded-control text-on-rail/60 hover:bg-on-rail/10 hover:text-on-rail focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-on-rail/50">
            <X size={18} />
          </button>
        </div>
        <p className="mt-2 text-[15px] leading-relaxed text-on-rail/90">{t(`tour.${s.key}B` as Key)}</p>
        {/* сколько осталось: полоска по шагам */}
        <div className="mt-4 h-1 overflow-hidden rounded-full bg-on-rail/15" aria-hidden>
          <div className="h-full rounded-full bg-accent transition-[width] duration-200 ease-standard"
               style={{ width: `${((step + 1) / STEPS.length) * 100}%` }} />
        </div>
        <div className="mt-4 flex items-center justify-end gap-2">
          {step > 0 && (
            <button onClick={() => onStep(step - 1)}
                    className="h-9 rounded-control px-3 text-sm font-medium text-on-rail/75 transition-colors duration-150 ease-standard hover:bg-on-rail/10 hover:text-on-rail focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-on-rail/50">
              {t("tour.prev")}
            </button>
          )}
          {/* светлая кнопка на темном окне (Button primary того же цвета, что окно) */}
          <button ref={next} onClick={() => (last ? close() : onStep(step + 1))}
                  className="h-9 rounded-control bg-surface px-4 text-sm font-semibold text-ink transition-[filter] duration-150 ease-standard hover:brightness-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">
            {last ? t("tour.finish") : t("tour.next")}
          </button>
        </div>
      </section>
    </>
  );
}
