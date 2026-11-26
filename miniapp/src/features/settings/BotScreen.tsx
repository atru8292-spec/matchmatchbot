import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Switch } from "@/components/ui/Switch";
import { fetchBotPaused, setBotPause, fetchSchedulerEnabled, setSchedulerEnabled } from "@/lib/api";

// Бот целиком: пауза (отвечает только тестовым номерам) и авто-рассылки (догоны, напоминания).
// Опасные переключения — через подтверждение.
export function BotScreen() {
  const qc = useQueryClient();
  const paused = useQuery({ queryKey: ["botPaused"], queryFn: fetchBotPaused });
  const sched = useQuery({ queryKey: ["schedulerEnabled"], queryFn: fetchSchedulerEnabled });
  const [ask, setAsk] = useState<null | "unpause" | "sched-on">(null);
  const [error, setError] = useState<string | null>(null);

  const pauseM = useMutation({
    mutationFn: (v: boolean) => setBotPause(v),
    onSuccess: (r) => { setError(null); qc.setQueryData(["botPaused"], r.botPaused); },
    onError: () => setError("Не переключилось, попробуй ещё раз"),
  });
  const schedM = useMutation({
    mutationFn: (v: boolean) => setSchedulerEnabled(v),
    onSuccess: (r) => { setError(null); qc.setQueryData(["schedulerEnabled"], r.schedulerEnabled); },
    onError: () => setError("Не переключилось, попробуй ещё раз"),
  });

  return (
    <div className="px-4 py-4">
      <h1 className="text-xl text-ink">Бот</h1>
      <div className="mt-4 divide-y divide-line rounded-card border border-line bg-surface">
        <Row
          label="Пауза"
          hint={paused.data ? "Отвечает только тестовым номерам" : "Отвечает всем лидам"}
          checked={!!paused.data}
          disabled={paused.data === undefined || pauseM.isPending}
          onChange={(v) => (v ? pauseM.mutate(true) : setAsk("unpause"))}
        />
        <Row
          label="Авто-рассылки"
          hint="Догоны молчащим, напоминания про ивент и созвон"
          checked={!!sched.data}
          disabled={sched.data === undefined || schedM.isPending}
          onChange={(v) => (v ? setAsk("sched-on") : schedM.mutate(false))}
        />
      </div>
      {error && <p role="alert" className="mt-3 text-sm text-danger">{error}</p>}

      <ConfirmDialog
        open={ask === "unpause"} onOpenChange={(o) => !o && setAsk(null)} danger
        title="Снять паузу?" description="Бот начнёт отвечать настоящим лидам."
        confirmLabel="Снять паузу" onConfirm={() => { setAsk(null); pauseM.mutate(false); }}
      />
      <ConfirmDialog
        open={ask === "sched-on"} onOpenChange={(o) => !o && setAsk(null)}
        title="Включить авто-рассылки?" description="Бот сам начнёт писать лидам догоны и напоминания."
        confirmLabel="Включить" onConfirm={() => { setAsk(null); schedM.mutate(true); }}
      />
    </div>
  );
}

function Row({ label, hint, checked, disabled, onChange }: {
  label: string; hint: string; checked: boolean; disabled?: boolean; onChange: (v: boolean) => void;
}) {
  return (
    <div className="flex items-center gap-4 px-4 py-3.5">
      <div className="min-w-0 flex-1">
        <div className="text-[15px] font-medium text-ink">{label}</div>
        <div className="text-[13px] text-muted">{hint}</div>
      </div>
      <Switch checked={checked} onChange={onChange} disabled={disabled} aria-label={label} />
    </div>
  );
}
