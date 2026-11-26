import { useEffect, useState } from "react";

// Ширина экрана для раскладки (компьютер / телефон). SSR нет — window есть всегда.
export function useMediaQuery(query: string): boolean {
  const [match, setMatch] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const m = window.matchMedia(query);
    const on = () => setMatch(m.matches);
    on();
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, [query]);
  return match;
}

// lg (≥1024) — раскладка «компьютер»: меню слева, список и карточка рядом
export const DESKTOP = "(min-width: 1024px)";
// ≥1440 — в карточке лида переписка и анкета рядом, без вкладок (уже — чат слишком узкий, ревью 2026-11-26)
export const WIDE = "(min-width: 1440px)";
