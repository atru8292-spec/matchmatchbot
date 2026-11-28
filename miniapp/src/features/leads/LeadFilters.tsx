import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { SlidersHorizontal, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { fetchLeadFilterOptions } from "@/lib/api";
import { useT } from "@/lib/i18n";
import type { LeadFilterValue } from "@/lib/types";

export const NO_FILTERS: LeadFilterValue = {};

export function filtersCount(f: LeadFilterValue): number {
  return [f.source, f.city, f.ageMin != null || f.ageMax != null ? 1 : null, f.callSoon, f.taskOverdue].filter(Boolean).length;
}

const sel = "h-9 w-full rounded-control border border-line bg-surface px-2.5 text-[14px] text-ink outline-none focus:border-primary/60";

// Фильтры списка лидов (документ Риты, 2026-11-28): источник, город, возраст, звонок скоро, просроченная задача.
// Кнопка «Фильтры» раскрывает панель под строкой поиска; число на кнопке — сколько фильтров включено.
export function LeadFiltersButton({ value, open, onToggle, className, compact }: {
  value: LeadFilterValue; open: boolean; onToggle: () => void; className?: string; compact?: boolean;
}) {
  const t = useT();
  const n = filtersCount(value);
  return (
    <button onClick={onToggle} aria-expanded={open}
            className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-control border px-3 text-[14px] font-medium",
                          n ? "border-primary/60 text-ink" : "border-line text-muted hover:text-ink", className)}>
      <SlidersHorizontal size={16} />
      <span className={compact ? "sr-only" : undefined}>{t("filters.title")}</span>
      {n > 0 && <span className="grid h-5 min-w-5 place-items-center rounded-full bg-ink px-1 text-[12px] text-paper tabnums">{n}</span>}
    </button>
  );
}

export function LeadFiltersPanel({ value, onChange, className }: {
  value: LeadFilterValue; onChange: (v: LeadFilterValue) => void; className?: string;
}) {
  const t = useT();
  const { data } = useQuery({ queryKey: ["leadFilterOptions"], queryFn: fetchLeadFilterOptions, staleTime: 300_000 });
  const [ageMin, setAgeMin] = useState(value.ageMin != null ? String(value.ageMin) : "");
  const [ageMax, setAgeMax] = useState(value.ageMax != null ? String(value.ageMax) : "");
  const age = (s: string) => { const n = Number(s); return s && Number.isInteger(n) && n >= 18 && n <= 99 ? n : undefined; };
  const set = (patch: Partial<LeadFilterValue>) => onChange({ ...value, ...patch });
  return (
    <div className={cn("grid grid-cols-2 gap-x-3 gap-y-2.5 border-b border-line bg-surface px-4 py-3 sm:grid-cols-4 lg:px-5", className)}>
      <label className="block">
        <span className="mb-1 block text-[12px] text-muted">{t("filters.source")}</span>
        <select value={value.source ?? ""} onChange={(e) => set({ source: e.target.value || undefined })} className={sel}>
          <option value="">{t("filters.any")}</option>
          {(data?.sources ?? []).map((s) => <option key={s.code} value={s.code}>{s.label}</option>)}
          <option value="none">{t("filters.noSource")}</option>
        </select>
      </label>
      <label className="block">
        <span className="mb-1 block text-[12px] text-muted">{t("filters.city")}</span>
        <select value={value.city ?? ""} onChange={(e) => set({ city: e.target.value || undefined })} className={sel}>
          <option value="">{t("filters.any")}</option>
          {(data?.cities ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      </label>
      <div className="col-span-2 sm:col-span-1">
        <span className="mb-1 block text-[12px] text-muted">{t("filters.age")}</span>
        <div className="flex items-center gap-1.5">
          <input value={ageMin} inputMode="numeric" placeholder={t("filters.from")} aria-label={t("filters.ageFrom")}
                 onChange={(e) => { setAgeMin(e.target.value); set({ ageMin: age(e.target.value) }); }} className={cn(sel, "w-0 flex-1")} />
          <input value={ageMax} inputMode="numeric" placeholder={t("filters.to")} aria-label={t("filters.ageTo")}
                 onChange={(e) => { setAgeMax(e.target.value); set({ ageMax: age(e.target.value) }); }} className={cn(sel, "w-0 flex-1")} />
        </div>
      </div>
      <div className="col-span-2 flex flex-col justify-end gap-1.5 sm:col-span-1">
        <label className="flex items-center gap-2 text-[14px] text-ink">
          <input type="checkbox" checked={Boolean(value.callSoon)} onChange={(e) => set({ callSoon: e.target.checked || undefined })} />
          {t("filters.callSoon")}
        </label>
        <label className="flex items-center gap-2 text-[14px] text-ink">
          <input type="checkbox" checked={Boolean(value.taskOverdue)} onChange={(e) => set({ taskOverdue: e.target.checked || undefined })} />
          {t("filters.taskOverdue")}
        </label>
      </div>
      {filtersCount(value) > 0 && (
        <button onClick={() => { setAgeMin(""); setAgeMax(""); onChange(NO_FILTERS); }}
                className="col-span-2 inline-flex items-center gap-1 justify-self-start text-[13px] font-medium text-primary hover:underline sm:col-span-4">
          <X size={14} /> {t("filters.reset")}
        </button>
      )}
    </div>
  );
}
