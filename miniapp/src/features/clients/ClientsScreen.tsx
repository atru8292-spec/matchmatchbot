import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { UserCheck, Trash2, Plus, Search, X, ShieldCheck, MoreHorizontal } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { DESKTOP, useMediaQuery } from "@/lib/useMediaQuery";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { EmptyState } from "@/components/ui/EmptyState";
import { LeadRowSkeleton } from "@/components/ui/Skeleton";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { downloads, fetchClients, clientActions, type ClientsKind, type ClientsPage } from "@/lib/api";
import { DownloadButton } from "@/components/DownloadButton";
import { formatPhone, relativeTime, initials } from "@/lib/format";
import { useDebounced } from "@/lib/useDebounced";
import { cn } from "@/lib/cn";
import { tr, useT } from "@/lib/i18n";
import type { WhitelistClient } from "@/lib/types";

const KEY = ["clients"];

// Кто добавил: логины/ники команды — именем, метки массовых импортов — «импорт»
const TEAM: Record<string, string> = {
  "@arinashrr": "Арина", "@arina": "Арина", "@rusaencdmx1": "Аня", "@anya": "Аня", "@rita": "Рита",
};
function addedByLabel(v: string | null): string {
  if (!v) return "";
  if (TEAM[v]) return TEAM[v];
  if (v.startsWith("@") || v.startsWith("tg:")) return v;
  return tr("clients.byImport");
}
function reasonLabel(v: string | null): string {
  if (!v) return "";
  if (v === "personal_contact") return tr("clients.rPersonal");
  return v;
}

// «Клиенты» (2026-11-27): две вкладки — клиенты агентства и личные контакты Ани (4555 номеров
// из её телефона, бот им молчит). Компьютер — таблица, телефон — список. «Убрать» — в меню строки.
const PAGE = 200;
const MAX_ALL = 10000;

export function ClientsScreen({ onOpenLead }: { onOpenLead?: (phone: string) => void }) {
  const t = useT();
  const qc = useQueryClient();
  const desktop = useMediaQuery(DESKTOP);
  const [kind, setKind] = useState<ClientsKind>("clients");
  const [search, setSearch] = useState("");
  const [adding, setAdding] = useState(false);
  const debounced = useDebounced(search, 200);
  const [toRemove, setToRemove] = useState<WhitelistClient | null>(null);
  const [limit, setLimit] = useState(PAGE);          // «Показать ещё» / «Показать всех» (2026-12-02)

  const q = debounced.trim();
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: [...KEY, kind, q, limit],
    queryFn: () => fetchClients(q, kind, limit),
    placeholderData: (prev) => prev,  // не мигаем скелетоном на каждый символ поиска
  });

  const removeM = useMutation({
    mutationFn: (phone: string) => clientActions.remove(phone),
    onMutate: async (phone) => {
      await qc.cancelQueries({ queryKey: KEY });
      qc.setQueriesData<ClientsPage>({ queryKey: KEY }, (old) => old && ({
        ...old, clients: old.clients.filter((c) => c.phone !== phone), total: Math.max(0, old.total - 1),
      }));
    },
    onSettled: () => qc.invalidateQueries({ queryKey: KEY }),
  });

  const list = data?.clients ?? [];
  const total = data?.total ?? 0;

  const confirmRemove = () => {
    if (toRemove) removeM.mutate(toRemove.phone);
    setToRemove(null);
  };

  return (
    <div className="flex flex-col pb-6">
      <PageHeader<ClientsKind>
        title={t("nav.clients")}
        actions={<>
          <DownloadButton onDownload={() => downloads.clients(kind)} compact={!desktop} disabled={!total} />
          <Button size="sm" icon={<Plus size={16} />} onClick={() => setAdding(true)}>{t("clients.addShort")}</Button>
        </>}
        tabs={[
          { id: "clients", label: t("clients.tabClients"), count: data?.counts?.clients },
          { id: "contacts", label: t("clients.tabContacts"), count: data?.counts?.contacts },
        ]}
        tab={kind} onTab={(k) => { setKind(k); }}
      />
      <div className="space-y-3 px-4 pt-4 lg:px-0">
        {kind === "contacts" && <p className="text-[14px] text-muted">{t("clients.contactsHint")}</p>}
        <Input
          className="h-10 max-w-md"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={t("common.nameOrPhone")}
          inputMode="search"
          leading={<Search size={17} />}
          trailing={search ? (
            <button onClick={() => setSearch("")} aria-label={t("common.clear")} className="text-muted"><X size={16} /></button>
          ) : null}
        />
        {adding && <AddClientForm onDone={() => setAdding(false)} />}

        {isPending ? (
          <Card className="divide-y divide-line overflow-hidden">{Array.from({ length: 4 }).map((_, i) => <LeadRowSkeleton key={i} />)}</Card>
        ) : isError ? (
          <EmptyState icon={<UserCheck size={26} />} title={t("common.loadFailed")}
                      action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
        ) : list.length === 0 ? (
          <EmptyState icon={<ShieldCheck size={26} />} title={search ? t("common.nobodyFound") : t("clients.none")}
                      action={!search && kind === "clients" ? <Button size="sm" icon={<Plus size={16} />} onClick={() => setAdding(true)}>{t("clients.add")}</Button> : undefined} />
        ) : desktop ? (
          <table className="w-full border-separate border-spacing-0 overflow-hidden rounded-card border border-line bg-surface text-[14px]">
            <thead>
              <tr className="[&>th]:border-b [&>th]:border-line [&>th]:bg-elevated/50 [&>th]:px-3 [&>th]:py-2 [&>th]:text-left [&>th]:text-[12px] [&>th]:font-semibold [&>th]:text-muted">
                <th className="!pl-4">{t("table.name")}</th><th>{t("clients.colPhone")}</th><th>{t("clients.colWhy")}</th>
                <th>{t("clients.colBy")}</th><th>{t("clients.colWhen")}</th><th className="w-12 !pr-3"></th>
              </tr>
            </thead>
            <tbody>
              {list.map((c) => (
                <tr key={c.phone} onClick={() => c.leadPhone && onOpenLead?.(c.leadPhone)}
                    className={cn("[&>td]:border-b [&>td]:border-line [&>td]:px-3 [&>td]:py-2 [&:last-child>td]:border-b-0", c.leadPhone && onOpenLead && "cursor-pointer hover:bg-elevated/60")}>
                  <td className="!pl-4">
                    <span className="flex items-center gap-3">
                      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-elevated text-[12px] font-semibold text-muted">{initials(c.name, c.phone)}</span>
                      <span className={cn("truncate font-medium", c.name ? "text-ink" : "text-muted")}>{c.name || t("common.noName")}</span>
                    </span>
                  </td>
                  <td className="whitespace-nowrap text-ink tabnums">{formatPhone(c.phone)}</td>
                  <td className="max-w-[240px] truncate text-muted">{reasonLabel(c.reason)}</td>
                  <td className="text-muted">{addedByLabel(c.addedBy)}</td>
                  <td className="whitespace-nowrap text-muted">{c.addedAt ? relativeTime(c.addedAt) : ""}</td>
                  <td className="!pr-3" onClick={(e) => e.stopPropagation()}><RowMenu onRemove={() => setToRemove(c)} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Card className="divide-y divide-line overflow-hidden">
            {list.map((c) => (
              <div key={c.phone} className="flex items-center gap-3 px-4 py-3">
                <button onClick={() => c.leadPhone && onOpenLead?.(c.leadPhone)} disabled={!c.leadPhone} className="flex min-w-0 flex-1 items-center gap-3 text-left">
                  <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-elevated text-[12px] font-semibold text-muted">{initials(c.name, c.phone)}</span>
                  <span className="min-w-0">
                    <span className="block truncate text-[15px] font-medium text-ink">{c.name || formatPhone(c.phone)}</span>
                    <span className="block truncate text-[13px] text-muted">
                      {[c.name ? formatPhone(c.phone) : null, reasonLabel(c.reason), addedByLabel(c.addedBy)].filter(Boolean).join(", ")}
                    </span>
                  </span>
                </button>
                <RowMenu onRemove={() => setToRemove(c)} />
              </div>
            ))}
          </Card>
        )}
        {total > list.length && (
          <div className="flex flex-wrap items-center justify-center gap-2 px-1 text-[13px] text-muted">
            <span>{t("clients.shownOf", { shown: list.length, total })}</span>
            <Button variant="secondary" size="sm" onClick={() => setLimit((n) => n + PAGE)}>{t("table.more")}</Button>
            <Button variant="ghost" size="sm" onClick={() => setLimit(MAX_ALL)}>{t("clients.showAll")}</Button>
          </div>
        )}
      </div>

      <ConfirmDialog
        open={toRemove !== null}
        onOpenChange={(o) => !o && setToRemove(null)}
        title={t("clients.removeTitle")}
        description={
          <>{t("clients.removeDescPre")}
            <span className="font-medium text-ink">{toRemove?.name || formatPhone(toRemove?.phone ?? "")}</span>
            {t("clients.removeDescPost")}
          </>
        }
        confirmLabel={t("clients.remove")}
        danger
        onConfirm={confirmRemove}
      />
    </div>
  );
}

// ⋯ в строке: «Убрать из клиентов» (не корзиной на виду — её легко нажать случайно)
function RowMenu({ onRemove }: { onRemove: () => void }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", close); };
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button aria-label={t("nav.more")} aria-expanded={open} onClick={() => setOpen((o) => !o)}
              className="grid h-8 w-8 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink">
        <MoreHorizontal size={18} />
      </button>
      {open && (
        <div role="menu" className="absolute right-0 top-9 z-30 w-52 rounded-card border border-line bg-surface p-1 shadow-lift">
          <button role="menuitem" onClick={() => { setOpen(false); onRemove(); }}
                  className="flex h-9 w-full items-center gap-2 rounded-control px-2.5 text-left text-[14px] text-danger hover:bg-danger-bg">
            <Trash2 size={15} /> {t("card.removeClient")}
          </button>
        </div>
      )}
    </div>
  );
}

function AddClientForm({ onDone }: { onDone: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const open = true;
  const setOpen = (o: boolean) => { if (!o) onDone(); };
  const [phone, setPhone] = useState("");
  const [reason, setReason] = useState("");

  const addM = useMutation({
    mutationFn: () => clientActions.add(phone.trim(), reason.trim() || undefined),
    onSuccess: () => { setPhone(""); setReason(""); setOpen(false); },
    onSettled: () => qc.invalidateQueries({ queryKey: KEY }),
  });

  const canSubmit = phone.replace(/\D/g, "").length >= 8 && !addM.isPending;

  if (!open) {
    return (
      <button
        onClick={() => setOpen(true)}
        className={cn(
          "flex w-full items-center justify-center gap-2 rounded-control border border-dashed border-line py-3",
          "text-sm font-medium text-muted transition-colors duration-150 ease-standard hover:border-primary/50 hover:text-primary",
        )}
      >
        <Plus size={16} /> {t("clients.add")}
      </button>
    );
  }

  return (
    <Card className="space-y-2.5 p-3">
      <div className="flex items-center gap-1 text-[13px] font-semibold text-muted">
        <UserCheck size={13} /> {t("clients.new")}
      </div>
      <Input
        value={phone}
        onChange={(e) => setPhone(e.target.value)}
        placeholder={t("clients.phonePh")}
        inputMode="tel"
        autoFocus
      />
      <Input
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        placeholder={t("clients.reasonPh")}
      />
      <div className="flex justify-end gap-2">
        <Button variant="ghost" size="sm" onClick={() => { setOpen(false); setPhone(""); setReason(""); }}>
          {t("common.cancel")}
        </Button>
        <Button variant="primary" size="sm" disabled={!canSubmit} onClick={() => addM.mutate()}>
          {addM.isPending ? t("clients.adding") : t("common.add")}
        </Button>
      </div>
    </Card>
  );
}
