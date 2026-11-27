import { useState } from "react";
import { Download, LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useT } from "@/lib/i18n";

// «Скачать в Excel» — одна кнопка на все списки CRM (лиды, гости, созвоны, клиенты, отчёт).
// compact — только иконка (тесные места на телефоне).
export function DownloadButton({ onDownload, compact, disabled }: {
  onDownload: () => Promise<void>; compact?: boolean; disabled?: boolean;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const run = async () => {
    if (busy) return;
    setBusy(true); setFailed(false);
    try { await onDownload(); } catch { setFailed(true); } finally { setBusy(false); }
  };
  const icon = busy ? <LoaderCircle size={16} className="animate-spin" /> : <Download size={16} />;
  return (
    <Button variant="secondary" size="sm" onClick={run} disabled={disabled || busy} icon={icon}
            aria-label={t("dl.excel")} title={failed ? t("dl.failed") : t("dl.excelHint")}
            className={compact ? "px-2.5" : undefined}>
      {!compact && <span className={failed ? "text-danger" : undefined}>{failed ? t("dl.retry") : "Excel"}</span>}
    </Button>
  );
}
