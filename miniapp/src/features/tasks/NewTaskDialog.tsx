import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { addTask } from "@/lib/api";
import { cn } from "@/lib/cn";
import { dueInDaysCdmx, formatPhone } from "@/lib/format";
import { useT, type Key } from "@/lib/i18n";
import { isHandler } from "@/lib/team";
import { PersonPicker, type PickedPerson } from "@/features/people/PersonPicker";
import { NewLeadDialog } from "@/features/leads/NewLeadDialog";
import type { Lead } from "@/lib/types";

// «+ Задача» на экране «Задачи» (2026-12-02): выбрать человека поиском (и из «Старых клиентов»), текст или готовый
// вариант, срок. Кому задача: кто ведет человека; иначе тот, кто ставит (Аня/Рита).
const PRESETS: { labelKey: Key; days: number }[] = [
  { labelKey: "preset.followup", days: 2 }, { labelKey: "preset.payment", days: 1 }, { labelKey: "preset.callBack", days: 1 },
];
const DUE: { labelKey: Key; days: number }[] = [
  { labelKey: "time.today", days: 0 }, { labelKey: "time.tomorrow", days: 1 }, { labelKey: "due.in2", days: 2 },
  { labelKey: "due.in3", days: 3 }, { labelKey: "due.week", days: 7 },
];

// preset — человек уже выбран (кнопка «Задача» в карточке лида): сразу текст и срок
export function NewTaskDialog({ open, onOpenChange, userName, preset }: {
  open: boolean; onOpenChange: (o: boolean) => void; userName: string | null; preset?: PickedPerson;
}) {
  const t = useT();
  const qc = useQueryClient();
  // preset не кладем в state: лид в карточке мог измениться (новый «Ведет»), берем свежий (ревью 2026-12-08)
  const [picked, setWho] = useState<PickedPerson | null>(null);
  const who = preset ?? picked;
  const [title, setTitle] = useState("");
  const [days, setDays] = useState(1);
  const [creating, setCreating] = useState<{ phone?: string } | null>(null);   // нет в поиске — создать нового
  const save = useMutation({
    mutationFn: () => addTask(who!.lead.phone, {
      title: title.trim(), dueAt: dueInDaysCdmx(days),
      assignee: isHandler(who!.lead.owner ?? null) ? who!.lead.owner ?? null : isHandler(userName) ? userName : undefined,   // undefined: сервер поставит того, кто создал
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["tasks"] });
      qc.invalidateQueries({ queryKey: ["lead", who!.lead.phone] });
      reset(); onOpenChange(false);
    },
  });
  const reset = () => { setWho(null); setTitle(""); setDays(1); save.reset(); };
  const name = who ? who.lead.name || who.lead.whatsappName || formatPhone(who.lead.phone) : "";
  return (
    <Dialog.Root open={open} onOpenChange={(o) => { if (!o) reset(); onOpenChange(o); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 max-h-[92vh] w-[min(92vw,28rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-card border border-line bg-surface p-5 shadow-lift focus:outline-none">
          <Dialog.Title className="font-display text-lg font-semibold text-ink">{t("tasks.newTitle")}</Dialog.Title>
          <Dialog.Description className="mb-4 mt-1 text-sm text-muted">{who ? t("tasks.newFor") : t("tasks.newPick")}</Dialog.Description>
          {!who ? (
            open && <PersonPicker onPick={setWho} onCreate={(phone) => setCreating({ phone })} />
          ) : (
            <div className="space-y-3">
              <div className="flex items-center gap-2 rounded-control border border-line px-3 py-2">
                <span className="min-w-0 flex-1 truncate text-[14px] font-medium text-ink">{name}</span>
                {!preset && <button type="button" onClick={() => setWho(null)} aria-label={t("common.clear")} className="text-muted hover:text-ink"><X size={16} /></button>}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {PRESETS.map((p) => (
                  <button type="button" key={p.labelKey} onClick={() => { setTitle(t(p.labelKey)); setDays(p.days); }}
                          aria-pressed={title === t(p.labelKey)}
                          className={cn("h-7 rounded-control border px-2.5 text-[12px] font-medium",
                                        title === t(p.labelKey) ? "border-ink bg-ink text-paper" : "border-line text-ink hover:border-ink/40")}>
                    {t(p.labelKey)}
                  </button>
                ))}
              </div>
              <input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("side.whatToDo")}
                     className="h-10 w-full rounded-control border border-line bg-paper px-3 text-[14px] outline-none focus:border-primary/60 focus:ring-2 focus:ring-primary/20" />
              <div className="flex flex-wrap gap-1.5">
                {DUE.map((d) => (
                  <button type="button" key={d.days} onClick={() => setDays(d.days)} aria-pressed={days === d.days}
                          className={cn("h-7 rounded-control border px-2.5 text-[12px] font-medium",
                                        days === d.days ? "border-primary bg-primary text-on-primary" : "border-line text-muted hover:text-ink")}>
                    {t(d.labelKey)}
                  </button>
                ))}
              </div>
              {save.isError && <p className="text-[13px] text-danger">{t("fu.failed")}</p>}
            </div>
          )}
          <div className="mt-5 flex justify-end gap-2">
            <Dialog.Close asChild><Button variant="secondary" size="sm">{t("common.cancel")}</Button></Dialog.Close>
            {who && <Button size="sm" disabled={!title.trim() || save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
      <NewLeadDialog key={creating?.phone ?? ""} open={creating !== null} onOpenChange={(o) => !o && setCreating(null)}
                     defaults={{ phone: creating?.phone }}
                     onPick={(phone) => { setCreating(null); setWho({ lead: { phone, name: null } as unknown as Lead, old: false }); }} />
    </Dialog.Root>
  );
}
