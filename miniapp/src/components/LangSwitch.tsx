import { useEffect } from "react";
import { saveMyLang } from "@/lib/api";
import { cn } from "@/lib/cn";
import { getLang, setLang, useLang, useT, type Lang } from "@/lib/i18n";

const LANGS: [Lang, string][] = [["ru", "RU"], ["en", "EN"]];

// Переключатель языка интерфейса RU | EN. Переводит только интерфейс CRM:
// переписка с лидами, разборы созвонов и данные лидов остаются как пришли с сервера.
// Выбор сохраняется и на сервере: на этом языке бот «Лиды» пишет человеку (вопрос после созвона).
// язык, выбранный до 2026-12-02, сервер не знал: один раз за открытие CRM отправляем текущий (ревью)
let synced = false;

export function LangSwitch({ className, sync }: { className?: string; sync?: boolean }) {
  const lang = useLang();
  useEffect(() => {
    if (!sync || synced) return;     // только после входа (верхняя панель), на экране входа сервер не пустит
    synced = true;
    saveMyLang(getLang());
  }, [sync]);
  const t = useT();
  return (
    <div role="radiogroup" aria-label={t("lang.label")}
         className={cn("inline-flex shrink-0 rounded-control bg-elevated p-0.5", className)}>
      {LANGS.map(([l, label]) => (
        <button key={l} type="button" role="radio" aria-checked={lang === l} onClick={() => { setLang(l); saveMyLang(l); }}
                className={cn(
                  "h-7 min-w-[38px] rounded-[0.5rem] px-2 text-[12px] font-semibold transition-colors duration-150 ease-standard",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
                  lang === l ? "bg-surface text-ink shadow-soft" : "text-muted hover:text-ink",
                )}>
          {label}
        </button>
      ))}
    </div>
  );
}
