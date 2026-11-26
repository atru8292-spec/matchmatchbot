import { cn } from "@/lib/cn";
import { setLang, useLang, useT, type Lang } from "@/lib/i18n";

const LANGS: [Lang, string][] = [["ru", "RU"], ["en", "EN"]];

// Переключатель языка интерфейса RU | EN. Переводит только интерфейс CRM:
// переписка с лидами, разборы созвонов и данные лидов остаются как пришли с сервера.
export function LangSwitch({ className }: { className?: string }) {
  const lang = useLang();
  const t = useT();
  return (
    <div role="radiogroup" aria-label={t("lang.label")}
         className={cn("inline-flex shrink-0 rounded-control bg-elevated p-0.5", className)}>
      {LANGS.map(([l, label]) => (
        <button key={l} type="button" role="radio" aria-checked={lang === l} onClick={() => setLang(l)}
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
