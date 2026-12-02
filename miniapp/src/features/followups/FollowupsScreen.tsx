import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import { ImagePlus, Loader2, Pencil, Plus, Send, Trash2, Users, X } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { Switch } from "@/components/ui/Switch";
import { cn } from "@/lib/cn";
import { ApiError, fetchFollowups, followupActions, uploadFollowupMedia } from "@/lib/api";
import { useT, type Key } from "@/lib/i18n";
import { STAGES, stageName } from "@/lib/stages";
import type { FollowupInput, FollowupRule, FunnelStage } from "@/lib/types";

// «Фоллоу апы» (владелица 2026-12-02: «отдельную вкладку фоллоу апы… чтобы можно было добавить условие и текст и
// фото»). Сверху то, что бот шлет сам (в коде, только посмотреть), ниже свои: кому, когда, текст, до 3 фото.
// Шлет почасовой тик сервера с 10 до 20 по Мехико, каждому один раз (seguimientos.py).

const KEY = ["followups"];
const MAX_MEDIA = 3;
const inputCls = "w-full rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20";

// что уже шлет бот (тексты как у лида, условия — словами)
const SYSTEM: { when: Key; text: string }[] = [
  { when: "fu.sys.noData", text: "sigues soltero y buscando algo serio?" },
  { when: "fu.sys.partData", text: "Hola [nombre]! 🤍 para invitarte al evento me faltan solo un par de datos tuyos, me los pasas?" },
  { when: "fu.sys.noPhoto", text: "Hola [nombre]! 🤍 solo me faltan tus fotos para seguir, me mandas 2 o 3 por aquí?" },
  { when: "fu.sys.noCall", text: "Hola [nombre]! 🤍 ya tengo todo de tu parte. agendamos una videollamada?" },
  { when: "fu.sys.priceEvent", text: "Hola [nombre]! 🤍 cada evento es diferente, con nuevas invitadas, y el cupo es limitado. todavía estás a tiempo de apartar tu lugar" },
  { when: "fu.sys.priceAgency", text: "me gustaría enseñarte unos perfiles de nuevas mujeres que llegaron a nuestra agencia! estas disponible para una video llamada?" },
  { when: "fu.sys.agency", text: "Hola! Como estas? / Estas saliendo con alguien?" },
  { when: "fu.sys.eventT1", text: "" },
  { when: "fu.sys.eventDay", text: "" },
  { when: "fu.sys.callMorning", text: "buenos dias! tenemos una llamada hoy a las [hora]" },
];

const EMPTY: FollowupInput = { name: "", text: "", interest: "any", trigger: "silence", days: 3, stages: [], media: [] };
// «Не подошел» бот не пишет никогда — выбрать нельзя; «Новый» ставит бот
const ALL_STAGES = Object.keys(STAGES).filter((s) => s !== "new" && s !== "rejected") as FunnelStage[];

export function FollowupsScreen() {
  const t = useT();
  const { data, isPending, isError, refetch } = useQuery({ queryKey: KEY, queryFn: fetchFollowups });
  const [editing, setEditing] = useState<FollowupRule | "new" | null>(null);
  const rules = data?.rules ?? [];
  return (
    <div className="flex flex-col pb-8">
      <PageHeader title={t("nav.followups")} sub={t("fu.sub")}
                  actions={<Button size="sm" icon={<Plus size={15} />} onClick={() => setEditing("new")}>{t("fu.add")}</Button>} />
      <div className="space-y-6 px-4 pt-4 lg:px-0">
        {data && !data.autoOn && (
          <p className="rounded-card border border-line bg-accent-bg px-4 py-3 text-[14px] text-accent-ink">{t("fu.autoOff")}</p>
        )}
        <section>
          <h2 className="pb-2 text-[15px] font-semibold text-ink">{t("fu.mine")}</h2>
          {isPending ? (
            <Skeleton className="h-28 rounded-card" />
          ) : isError ? (
            <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
          ) : rules.length === 0 ? (
            <Card className="px-4 py-5 text-[14px] text-muted">{t("fu.none")}</Card>
          ) : (
            <div className="space-y-3">{rules.map((r) => <RuleCard key={r.id} rule={r} onEdit={() => setEditing(r)} />)}</div>
          )}
        </section>
        <section>
          <h2 className="text-[15px] font-semibold text-ink">{t("fu.system")}</h2>
          <p className="pb-2 text-[13px] text-muted">{t("fu.systemSub")}</p>
          <Card className="divide-y divide-line overflow-hidden">
            {SYSTEM.map((s) => (
              <div key={s.when} className="px-4 py-3">
                <p className="text-[14px] font-medium text-ink">{t(s.when)}</p>
                {s.text && <p className="mt-0.5 text-[13px] italic text-muted">«{s.text}»</p>}
              </div>
            ))}
          </Card>
        </section>
      </div>
      {editing && <RuleDialog rule={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

function useCondition() {
  const t = useT();
  return (r: FollowupInput) => {
    const who = t(`fu.interest.${r.interest}` as Key);
    const when = r.trigger === "silence" ? t("fu.whenSilence", { n: r.days }) : t("fu.whenStage", { n: r.days });
    const stages = r.stages.length ? r.stages.map((s) => stageName(s)).join(", ") : t("fu.anyStage");
    return `${who}. ${stages}. ${when}`;
  };
}

function RuleCard({ rule, onEdit }: { rule: FollowupRule; onEdit: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const condition = useCondition();
  const [count, setCount] = useState<number | null>(null);
  const [del, setDel] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: KEY });
  const toggle = useMutation({ mutationFn: (on: boolean) => followupActions.patch(rule.id, { enabled: on }), onSettled: refresh });
  const remove = useMutation({ mutationFn: () => followupActions.remove(rule.id), onSuccess: refresh });
  const countM = useMutation({ mutationFn: () => followupActions.count(rule.id), onSuccess: (d) => setCount(d.count) });
  const testM = useMutation({
    mutationFn: () => followupActions.test(rule.id),
    onSuccess: () => setNote(t("fu.testSent")),
    onError: (e) => setNote(e instanceof ApiError && e.status === 409 ? t("fu.testOnlyTesters") : t("fu.failed")),
  });
  return (
    <Card className="px-4 py-3">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-semibold text-ink">{rule.name}</p>
          <p className="text-[13px] text-muted">{condition(rule)}</p>
        </div>
        <Switch checked={rule.enabled} disabled={toggle.isPending} onChange={(v) => toggle.mutate(v)} aria-label={t("fu.enabled")} />
      </div>
      <p className="mt-2 whitespace-pre-line text-[14px] text-ink">{rule.text}</p>
      {rule.media.length > 0 && (
        <div className="mt-2 flex gap-2">{rule.media.map((u) => <Thumb key={u} url={u} />)}</div>
      )}
      <p className="mt-2 text-[12px] text-muted">{t("fu.sentStats", { total: rule.total, week: rule.week })}</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" icon={<Users size={15} />} disabled={countM.isPending} onClick={() => countM.mutate()}>
          {count === null ? t("fu.countNow") : t("fu.countIs", { n: count })}
        </Button>
        <Button size="sm" variant="secondary" icon={<Send size={15} />} disabled={testM.isPending} onClick={() => testM.mutate()}>{t("fu.testMe")}</Button>
        <Button size="sm" variant="ghost" icon={<Pencil size={15} />} onClick={onEdit}>{t("common.edit")}</Button>
        <Button size="sm" variant="ghost" icon={<Trash2 size={15} />} onClick={() => setDel(true)}>{t("common.delete")}</Button>
        {note && <span className="text-[13px] text-muted">{note}</span>}
      </div>
      <ConfirmDialog open={del} onOpenChange={setDel} danger title={t("fu.deleteQ")} description={t("fu.deleteDesc")}
                     confirmLabel={t("common.delete")} onConfirm={() => { setDel(false); remove.mutate(); }} />
    </Card>
  );
}

function Thumb({ url, onRemove }: { url: string; onRemove?: () => void }) {
  const video = /\.(mp4|mov|webm|m4v)(\?|$)/i.test(url);
  return (
    <span className="relative inline-block h-16 w-16 overflow-hidden rounded-control border border-line bg-elevated">
      {video ? <video src={url} className="h-full w-full object-cover" muted /> : <img src={url} alt="" className="h-full w-full object-cover" />}
      {onRemove && (
        <button type="button" onClick={onRemove} aria-label="remove"
                className="absolute right-0.5 top-0.5 grid h-5 w-5 place-items-center rounded-full bg-ink/70 text-paper"><X size={12} /></button>
      )}
    </span>
  );
}

function Seg<T extends string>({ value, options, onChange }: { value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {options.map(([v, label]) => (
        <button key={v} type="button" onClick={() => onChange(v)} aria-pressed={value === v}
                className={cn("h-8 rounded-control border px-3 text-[13px] font-medium",
                              value === v ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
          {label}
        </button>
      ))}
    </div>
  );
}

function RuleDialog({ rule, onClose }: { rule: FollowupRule | null; onClose: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const [f, setF] = useState<FollowupInput>(rule ? { name: rule.name, text: rule.text, interest: rule.interest, trigger: rule.trigger,
                                                      days: rule.days, stages: rule.stages, media: rule.media } : EMPTY);
  const [err, setErr] = useState<string | null>(null);
  const set = (p: Partial<FollowupInput>) => setF((x) => ({ ...x, ...p }));
  const save = useMutation({
    mutationFn: () => (rule ? followupActions.patch(rule.id, f) : followupActions.create(f)),
    onSuccess: () => { qc.invalidateQueries({ queryKey: KEY }); onClose(); },
    onError: (e) => setErr(e instanceof ApiError ? `${t("fu.failed")} (${e.message})` : t("fu.failed")),
  });
  const upload = useMutation({
    mutationFn: (file: File) => uploadFollowupMedia(file),
    onSuccess: (d) => set({ media: [...f.media, d.url].slice(0, MAX_MEDIA) }),
    onError: (e) => setErr(e instanceof ApiError ? e.message : t("fu.failed")),
  });
  const stageOk = f.trigger === "silence" || f.stages.length > 0;
  const ok = f.text.trim().length > 0 && f.days >= 1 && stageOk;
  const toggleStage = (s: FunnelStage) => set({ stages: f.stages.includes(s) ? f.stages.filter((x) => x !== s) : [...f.stages, s] });
  return (
    <Dialog.Root open onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 max-h-[92vh] w-[min(94vw,34rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-card border border-line bg-surface p-5 shadow-lift focus:outline-none">
          <Dialog.Title className="font-display text-lg font-semibold text-ink">{rule ? t("fu.editTitle") : t("fu.newTitle")}</Dialog.Title>
          <Dialog.Description className="mt-1 text-[13px] text-muted">{t("fu.dialogHint")}</Dialog.Description>
          <div className="mt-4 space-y-4">
            <label className="block">
              <span className="text-[13px] font-medium text-ink">{t("fu.name")}</span>
              <input className={cn(inputCls, "mt-1 h-10")} value={f.name} onChange={(e) => set({ name: e.target.value })} placeholder={t("fu.namePh")} />
            </label>
            <div>
              <span className="text-[13px] font-medium text-ink">{t("fu.who")}</span>
              <div className="mt-1"><Seg value={f.interest} onChange={(v) => set({ interest: v })}
                options={[["any", t("fu.interest.any")], ["event", t("fu.interest.event")], ["agency", t("fu.interest.agency")]]} /></div>
            </div>
            <div>
              <span className="text-[13px] font-medium text-ink">{t("fu.stages")}</span>
              <div className="mt-1 flex flex-wrap gap-1.5">
                {ALL_STAGES.map((s) => (
                  <button key={s} type="button" onClick={() => toggleStage(s)} aria-pressed={f.stages.includes(s)}
                          className={cn("h-7 rounded-control border px-2.5 text-[12px] font-medium",
                                        f.stages.includes(s) ? "border-primary bg-primary text-on-primary" : "border-line text-ink hover:border-ink/40")}>
                    {stageName(s)}
                  </button>
                ))}
              </div>
              <p className="mt-1 text-[12px] text-muted">{f.stages.length ? "" : t("fu.anyStageHint")}</p>
            </div>
            <div>
              <span className="text-[13px] font-medium text-ink">{t("fu.when")}</span>
              <div className="mt-1"><Seg value={f.trigger} onChange={(v) => set({ trigger: v })}
                options={[["silence", t("fu.trigger.silence")], ["stage", t("fu.trigger.stage")]]} /></div>
              <div className="mt-2 flex items-center gap-2 text-[14px] text-ink">
                <input type="number" min={1} max={365} className="h-9 w-20 rounded-control border border-line bg-paper px-3 text-[15px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" value={f.days}
                       onChange={(e) => set({ days: Math.max(1, Number(e.target.value) || 1) })} />
                <span>{t("fu.days")}</span>
              </div>
              {!stageOk && <p className="mt-1 text-[12px] text-danger">{t("fu.needStage")}</p>}
            </div>
            <label className="block">
              <span className="text-[13px] font-medium text-ink">{t("fu.text")}</span>
              <textarea rows={5} className={cn(inputCls, "mt-1 py-2")} value={f.text} onChange={(e) => set({ text: e.target.value })}
                        placeholder="Hola [nombre]! 🤍 …" />
              <span className="mt-1 block text-[12px] text-muted">{t("fu.textHint")}</span>
            </label>
            <div>
              <span className="text-[13px] font-medium text-ink">{t("fu.media")}</span>
              <div className="mt-1 flex flex-wrap items-center gap-2">
                {f.media.map((u) => <Thumb key={u} url={u} onRemove={() => set({ media: f.media.filter((x) => x !== u) })} />)}
                {f.media.length < MAX_MEDIA && (
                  <label className="grid h-16 w-16 cursor-pointer place-items-center rounded-control border border-dashed border-line text-muted hover:text-ink">
                    {upload.isPending ? <Loader2 size={18} className="animate-spin" /> : <ImagePlus size={18} />}
                    <input type="file" accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime" className="sr-only"
                           onChange={(e) => { const file = e.target.files?.[0]; if (file) upload.mutate(file); e.target.value = ""; }} />
                  </label>
                )}
              </div>
            </div>
            {!rule && <p className="text-[12px] text-muted">{t("fu.offFirst")}</p>}
            {err && <p className="text-[13px] text-danger">{err}</p>}
          </div>
          <div className="mt-5 flex justify-end gap-2">
            <Dialog.Close asChild><Button variant="secondary" size="sm">{t("common.cancel")}</Button></Dialog.Close>
            <Button size="sm" disabled={!ok || save.isPending || upload.isPending} onClick={() => { setErr(null); save.mutate(); }}>{t("common.save")}</Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
