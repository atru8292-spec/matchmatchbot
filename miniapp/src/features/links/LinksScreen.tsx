import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import { Check, Copy, Link2, Loader2, Pencil, Plus, Trash2, X } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { LeadRowSkeleton } from "@/components/ui/Skeleton";
import { addLink, deleteLink, fetchLinks, patchLink } from "@/lib/api";
import { useT } from "@/lib/i18n";
import type { LeadLink } from "@/lib/types";

const KEY = ["links"];
const inputCls = "h-10 w-full rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20";

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // в Telegram на части телефонов clipboard API нет — старый способ через выделение
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      return document.execCommand("copy");
    } catch {
      return false;
    } finally {
      document.body.removeChild(ta);
    }
  }
}

// «Ссылки» (владелица 2026-11-28): какую ссылку куда ставить и кому давать. У каждой своя метка — по ней бот
// записывает, откуда пришел лид; рядом — сколько лидов пришло, сколько дошли до звонка и купили.
export function LinksScreen() {
  const t = useT();
  const qc = useQueryClient();
  const { data, isPending, isError, refetch } = useQuery({ queryKey: KEY, queryFn: fetchLinks });
  const [editing, setEditing] = useState<LeadLink | "new" | null>(null);
  const [toDelete, setToDelete] = useState<LeadLink | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [fresh, setFresh] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const done = (d: Awaited<ReturnType<typeof fetchLinks>>) => { qc.setQueryData(KEY, d); setEditing(null); };
  const save = useMutation({
    mutationFn: (v: { code?: string; label: string; where: string; who: string }) =>
      v.code ? patchLink(v.code, { label: v.label, where: v.where, who: v.who }) : addLink(v),
    onSuccess: (d) => { done(d); setErr(null); if (d.created) setFresh(d.created); },
    onError: () => setErr(t("links.saveFailed")),
  });
  const del = useMutation({
    mutationFn: (code: string) => deleteLink(code),
    onSuccess: (d) => { qc.setQueryData(KEY, d); setErr(null); },
    onError: () => setErr(t("links.deleteFailed")),
  });

  const copy = async (l: { code: string; url: string }) => {
    if (await copyText(l.url)) {
      setCopied(l.code);
      setErr(null);
      window.setTimeout(() => setCopied((c) => (c === l.code ? null : c)), 2000);
    } else {
      setErr(t("links.copyFailed"));
    }
  };
  const links = data?.links ?? [];

  return (
    <div className="flex flex-col pb-6">
      <PageHeader title={t("links.title")} sub={t("links.sub")}
                  actions={<Button size="sm" icon={<Plus size={16} />} onClick={() => setEditing("new")}>{t("links.add")}</Button>} />
      <div className="space-y-3 px-4 pt-3 lg:px-0">
        {err && <p role="alert" className="rounded-control border border-danger/30 bg-danger-bg px-3 py-2 text-[14px] text-danger">{err}</p>}
        {isPending ? (
          <Card className="divide-y divide-line overflow-hidden">{Array.from({ length: 4 }).map((_, i) => <LeadRowSkeleton key={i} />)}</Card>
        ) : isError ? (
          <EmptyState icon={<Link2 size={26} />} title={t("common.loadFailed")}
                      action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
        ) : links.length === 0 ? (
          <EmptyState icon={<Link2 size={26} />} title={t("links.empty")}
                      action={<Button size="sm" icon={<Plus size={16} />} onClick={() => setEditing("new")}>{t("links.add")}</Button>} />
        ) : (
          <Card className="divide-y divide-line overflow-hidden">
            {links.map((l) => (
              <article key={l.code} className={"px-4 py-3.5 " + (fresh === l.code ? "bg-success-bg/40" : "")}>
                <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
                  <div className="min-w-0 flex-1 basis-72">
                    <div className="flex items-center gap-2">
                      <h2 className="text-[15px] font-semibold text-ink">{l.label}</h2>
                      <button onClick={() => setEditing(l)} aria-label={t("links.edit")}
                              className="grid h-7 w-7 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink"><Pencil size={14} /></button>
                      <button onClick={() => setToDelete(l)} aria-label={t("links.delete")}
                              className="grid h-7 w-7 place-items-center rounded-control text-muted hover:bg-elevated hover:text-danger"><Trash2 size={14} /></button>
                    </div>
                    <div className="mt-1.5 flex min-w-0 flex-wrap items-center gap-2">
                      {/* адрес целиком, без https:// — метка в конце видна (по ней ссылки и различаются) */}
                      <span className="min-w-0 break-all rounded-control bg-elevated px-2 py-1 text-[13px] text-muted">
                        {l.url.replace(/^https?:\/\//, "").replace(/\?start=.*$/, "")}?start=<b className="font-semibold text-ink">{l.code}</b>
                      </span>
                      <Button size="sm" variant="secondary"
                              icon={copied === l.code ? <Check size={15} /> : <Copy size={15} />} onClick={() => copy(l)}>
                        {copied === l.code ? t("links.copied") : t("links.copy")}
                      </Button>
                    </div>
                    <dl className="mt-2 grid gap-1 text-[14px] sm:grid-cols-2 sm:gap-x-6">
                      <div><dt className="text-[12px] text-muted">{t("links.where")}</dt><dd className={l.where ? "text-ink" : "text-muted"}>{l.where || t("prof.notSet")}</dd></div>
                      <div><dt className="text-[12px] text-muted">{t("links.who")}</dt><dd className={l.who ? "text-ink" : "text-muted"}>{l.who || t("prof.notSet")}</dd></div>
                    </dl>
                  </div>
                  <dl className="flex gap-5 sm:text-right">
                    <div>
                      <dt className="text-[12px] text-muted">{t("links.leads")}</dt>
                      <dd className="text-[18px] font-semibold text-ink tabnums">{l.leads}</dd>
                      <dd className="text-[12px] text-muted tabnums">{t("links.leads30", { n: l.leads30 })}</dd>
                    </div>
                    <div>
                      <dt className="text-[12px] text-muted">{t("links.calls")}</dt>
                      <dd className="text-[18px] font-semibold text-ink tabnums">{l.calls}</dd>
                    </div>
                    <div>
                      <dt className="text-[12px] text-muted">{t("links.won")}</dt>
                      <dd className={"text-[18px] font-semibold tabnums " + (l.won > 0 ? "text-success" : "text-ink")}>{l.won}</dd>
                    </div>
                  </dl>
                </div>
              </article>
            ))}
          </Card>
        )}
        {(data?.other.length ?? 0) > 0 && (
          <section className="pt-2">
            <h2 className="text-[14px] font-semibold text-ink">{t("links.other")}</h2>
            <p className="text-[13px] text-muted">{t("links.otherSub")}</p>
            <ul className="mt-1.5 divide-y divide-line rounded-card border border-line bg-surface">
              {data!.other.map((o) => (
                <li key={o.code} className="flex items-center gap-3 px-4 py-2 text-[14px]">
                  <code className="text-ink">{o.code}</code>
                  <span className="ml-auto text-muted tabnums">{t("links.leads")} {o.leads}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
      {editing && (
        <LinkDialog link={editing === "new" ? null : editing} pending={save.isPending} onClose={() => setEditing(null)}
                    onSave={(v) => save.mutate({ ...v, code: editing === "new" ? undefined : editing.code })} />
      )}
      <ConfirmDialog open={toDelete !== null} onOpenChange={(o) => !o && setToDelete(null)}
                     title={t("links.deleteQ")} confirmLabel={t("links.delete")} danger
                     onConfirm={() => { if (toDelete) del.mutate(toDelete.code); setToDelete(null); }} />
    </div>
  );
}

function LinkDialog({ link, pending, onClose, onSave }: {
  link: LeadLink | null; pending?: boolean; onClose: () => void;
  onSave: (v: { label: string; where: string; who: string }) => void;
}) {
  const t = useT();
  const [label, setLabel] = useState(link?.label ?? "");
  const [where, setWhere] = useState(link?.where ?? "");
  const [who, setWho] = useState(link?.who ?? "");
  const ok = label.trim().length > 0;
  return (
    <Dialog.Root open onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[min(92vw,28rem)] -translate-x-1/2 -translate-y-1/2 rounded-card border border-line bg-surface p-5 shadow-lift focus:outline-none">
          <div className="flex items-start justify-between gap-3">
            <Dialog.Title className="font-display text-lg font-semibold text-ink">
              {link ? t("links.editTitle", { name: link.label }) : t("links.newTitle")}
            </Dialog.Title>
            <Dialog.Close aria-label={t("common.close")} className="grid h-8 w-8 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink"><X size={18} /></Dialog.Close>
          </div>
          <form className="mt-4 space-y-3" onSubmit={(e) => { e.preventDefault(); if (ok) onSave({ label: label.trim(), where: where.trim(), who: who.trim() }); }}>
            <label className="block">
              <span className="mb-1 block text-sm text-muted">{t("links.name")}</span>
              <input autoFocus value={label} onChange={(e) => setLabel(e.target.value)} placeholder={t("links.namePh")} className={inputCls} />
            </label>
            <label className="block">
              <span className="mb-1 block text-sm text-muted">{t("links.where")}</span>
              <input value={where} onChange={(e) => setWhere(e.target.value)} placeholder={t("links.wherePh")} className={inputCls} />
            </label>
            <label className="block">
              <span className="mb-1 block text-sm text-muted">{t("links.who")}</span>
              <input value={who} onChange={(e) => setWho(e.target.value)} placeholder={t("links.whoPh")} className={inputCls} />
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
              <Button type="submit" size="sm" disabled={pending || !ok}>
                {pending ? <Loader2 size={16} className="animate-spin" /> : t("common.save")}
              </Button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
