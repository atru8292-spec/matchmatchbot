import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Switch } from "@/components/ui/Switch";
import { fetchBotPaused, setBotPause, fetchSchedulerEnabled, setSchedulerEnabled } from "@/lib/api";
import { useT } from "@/lib/i18n";

// Бот целиком: пауза (отвечает только тестовым номерам) и авто-рассылки (догоны, напоминания).
// Опасные переключения — через подтверждение.
export function BotScreen() {
  const t = useT();
  const qc = useQueryClient();
  const paused = useQuery({ queryKey: ["botPaused"], queryFn: fetchBotPaused });
  const sched = useQuery({ queryKey: ["schedulerEnabled"], queryFn: fetchSchedulerEnabled });
  const [ask, setAsk] = useState<null | "unpause" | "sched-on">(null);
  const [error, setError] = useState<string | null>(null);

  const pauseM = useMutation({
    mutationFn: (v: boolean) => setBotPause(v),
    onSuccess: (r) => { setError(null); qc.setQueryData(["botPaused"], r.botPaused); },
    onError: () => setError(t("bot.toggleFailed")),
  });
  const schedM = useMutation({
    mutationFn: (v: boolean) => setSchedulerEnabled(v),
    onSuccess: (r) => { setError(null); qc.setQueryData(["schedulerEnabled"], r.schedulerEnabled); },
    onError: () => setError(t("bot.toggleFailed")),
  });

  return (
    <div className="px-4 py-4">
      <h1 className="text-xl text-ink">{t("nav.bot")}</h1>
      <div className="mt-4 divide-y divide-line rounded-card border border-line bg-surface">
        <Row
          label={t("bot.pause")}
          hint={paused.data ? t("bot.pauseOnHint") : t("bot.pauseOffHint")}
          checked={!!paused.data}
          disabled={paused.data === undefined || pauseM.isPending}
          onChange={(v) => (v ? pauseM.mutate(true) : setAsk("unpause"))}
        />
        <Row
          label={t("bot.auto")}
          hint={t("bot.autoHint")}
          checked={!!sched.data}
          disabled={sched.data === undefined || schedM.isPending}
          onChange={(v) => (v ? setAsk("sched-on") : schedM.mutate(false))}
        />
      </div>
      {error && <p role="alert" className="mt-3 text-sm text-danger">{error}</p>}

      <ConfirmDialog
        open={ask === "unpause"} onOpenChange={(o) => !o && setAsk(null)} danger
        title={t("bot.unpauseTitle")} description={t("bot.unpauseDesc")}
        confirmLabel={t("bot.unpauseConfirm")} onConfirm={() => { setAsk(null); pauseM.mutate(false); }}
      />
      <ConfirmDialog
        open={ask === "sched-on"} onOpenChange={(o) => !o && setAsk(null)}
        title={t("bot.autoOnTitle")} description={t("bot.autoOnDesc")}
        confirmLabel={t("bot.autoOnConfirm")} onConfirm={() => { setAsk(null); schedM.mutate(true); }}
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
