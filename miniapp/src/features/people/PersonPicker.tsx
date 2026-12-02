import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { Input } from "@/components/ui/Input";
import { fetchLeads } from "@/lib/api";
import { formatPhone, profileLine } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { useDebounced } from "@/lib/useDebounced";
import type { Lead } from "@/lib/types";

// Поиск человека по имени или телефону: среди всех (и клиентов) и в «Старых клиентах» WhatsApp (2026-12-02:
// «выбрать лида из прошлых, если Рита раньше поняла, что клиент»). Старые помечены.
export interface PickedPerson { lead: Lead; old: boolean }

// onCreate — «нет в списке»: создать нового; если набран номер, его и подставить (2026-12-02: «номер набрать нельзя»)
export function PersonPicker({ onPick, disabled, onCreate }: {
  onPick: (p: PickedPerson) => void; disabled?: boolean; onCreate?: (phone?: string) => void;
}) {
  const t = useT();
  const [search, setSearch] = useState("");
  const q = useDebounced(search, 250).trim();
  const on = q.length > 1;
  const active = useQuery({ queryKey: ["leads", "pick", q], enabled: on, placeholderData: keepPreviousData,
                            queryFn: () => fetchLeads({ search: q, sort: "recent", limit: 8, clients: true }) });
  // пока ничего не набрали — последние, кто писал (2026-12-02: «последние показать»)
  const recent = useQuery({ queryKey: ["leads", "pick-recent"], enabled: !on,
                            queryFn: () => fetchLeads({ sort: "recent", limit: 8 }) });
  const old = useQuery({ queryKey: ["leads", "pick-old", q], enabled: on, placeholderData: keepPreviousData,
                         queryFn: () => fetchLeads({ search: q, sort: "recent", limit: 5, archive: true }) });
  const seen = new Set<string>();
  // обычный поиск тоже находит старых клиентов: метку ставим по списку из «Старых клиентов» (ревью 2026-12-02)
  const oldPhones = new Set((old.data?.leads ?? []).map((l) => l.phone));
  const list: PickedPerson[] = on ? [
    ...(active.data?.leads ?? []).map((lead) => ({ lead, old: oldPhones.has(lead.phone) })),
    ...(old.data?.leads ?? []).map((lead) => ({ lead, old: true })),
  ].filter((p) => (seen.has(p.lead.phone) ? false : (seen.add(p.lead.phone), true)))
    : (recent.data?.leads ?? []).map((lead) => ({ lead, old: false }));
  const typedPhone = /^[+\d][\d\s()-]{6,}$/.test(search.trim()) ? search.trim() : undefined;
  const loading = active.isFetching || old.isFetching;
  return (
    <div>
      <Input className="h-10" autoFocus value={search} onChange={(e) => setSearch(e.target.value)}
             placeholder={t("common.nameOrPhone")} inputMode="search" leading={<Search size={17} />} />
      {!on && list.length > 0 && <p className="pt-3 text-[12px] font-medium text-muted">{t("pick.recent")}</p>}
      <ul className="mt-2 max-h-64 divide-y divide-line overflow-y-auto">
        {list.map(({ lead, old: isOld }) => (
          <li key={lead.phone}>
            <button type="button" disabled={disabled} onClick={() => onPick({ lead, old: isOld })}
                    className="flex w-full items-center gap-2 px-1 py-2.5 text-left hover:bg-elevated/60 disabled:opacity-60">
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14px] font-medium text-ink">{lead.name || lead.whatsappName || formatPhone(lead.phone)}</span>
                <span className="block truncate text-[12px] text-muted">{profileLine(lead) || formatPhone(lead.phone)}</span>
              </span>
              {isOld && <span className="shrink-0 rounded-control bg-elevated px-2 py-0.5 text-[11px] font-medium text-muted">{t("pick.old")}</span>}
            </button>
          </li>
        ))}
        {on && !loading && list.length === 0 && <li className="px-1 py-3 text-[14px] text-muted">{t("common.nobodyFound")}</li>}
      </ul>
      {onCreate && (
        <button type="button" onClick={() => onCreate(typedPhone)}
                className="mt-3 text-[13px] font-medium text-primary hover:underline">
          {typedPhone ? t("pick.createWith", { phone: typedPhone }) : t("deal.createNew")}
        </button>
      )}
    </div>
  );
}
