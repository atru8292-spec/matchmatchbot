import { useEffect, useRef, useState, type FormEvent } from "react";
import { Eye, EyeOff, LoaderCircle } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { fetchCrmUsers, login, MIN_PASSWORD, setPasswordByInvite, type Invite } from "@/lib/auth";
import { useT } from "@/lib/i18n";
import { LangSwitch } from "@/components/LangSwitch";

// Экран входа в CRM с компьютера (2026-11-26): выбрать себя, ввести пароль.
// Без invite — вход; с invite (разовая ссылка) — придумать пароль и сразу войти.
// Последний выбранный человек запоминается в этом браузере.

const LAST_LOGIN_KEY = "mm_crm_last_login";

function readLastLogin(): string | null {
  try { return localStorage.getItem(LAST_LOGIN_KEY); } catch { return null; }
}
function saveLastLogin(v: string) {
  try { localStorage.setItem(LAST_LOGIN_KEY, v); } catch { /* приватный режим */ }
}

function Shell({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  return (
    <div className="relative flex min-h-full items-start justify-center bg-paper px-4 py-16 sm:items-center sm:py-0">
      <LangSwitch className="absolute right-4 top-4" />
      <div className="w-full max-w-[380px]">
        <p className="mb-8 font-display text-[15px] font-semibold tracking-tight text-ink">
          MatchMatch <span className="text-muted font-medium">CRM</span>
        </p>
        <h1 className="text-[26px] text-ink">{title}</h1>
        {subtitle && <p className="mt-2 text-[15px] leading-relaxed text-muted">{subtitle}</p>}
        <div className="mt-8">{children}</div>
      </div>
    </div>
  );
}

function PasswordField({ id, label, value, onChange, autoComplete, autoFocus, invalid }: {
  id: string; label: string; value: string; onChange: (v: string) => void;
  autoComplete: string; autoFocus?: boolean; invalid?: boolean;
}) {
  const t = useT();
  const [shown, setShown] = useState(false);
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink">{label}</label>
      <div className={cn(
        "flex h-12 items-center rounded-control border bg-surface pl-3.5 pr-1",
        "focus-within:ring-2 transition-[border-color,box-shadow] duration-150 ease-standard",
        invalid ? "border-danger focus-within:ring-danger/20" : "border-line focus-within:border-primary/60 focus-within:ring-primary/20",
      )}>
        <input
          id={id}
          type={shown ? "text" : "password"}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          autoComplete={autoComplete}
          autoFocus={autoFocus}
          aria-invalid={invalid || undefined}
          className="min-w-0 flex-1 bg-transparent text-[16px] text-ink outline-none"
        />
        <button
          type="button"
          onClick={() => setShown((s) => !s)}
          aria-label={shown ? t("login.hidePassword") : t("login.showPassword")}
          className="grid h-10 w-10 place-items-center rounded-control text-muted hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
        >
          {shown ? <EyeOff size={18} /> : <Eye size={18} />}
        </button>
      </div>
    </div>
  );
}

export function LoginScreen({ onLoggedIn }: { onLoggedIn: () => void }) {
  const t = useT();
  const users = useQuery({ queryKey: ["crm-users"], queryFn: fetchCrmUsers, staleTime: Infinity });
  const [who, setWho] = useState<string | null>(readLastLogin());
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pwdRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (users.data && who && !users.data.some((u) => u.login === who)) setWho(null);
  }, [users.data, who]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!who) { setError(t("login.pickWho")); return; }
    if (!password) { setError(t("login.enterPassword")); return; }
    setBusy(true);
    setError(null);
    try {
      await login(who, password);
      saveLastLogin(who);
      onLoggedIn();
    } catch (err: any) {
      setError(err?.status === 401 ? t("login.wrongPassword") : err?.message || t("login.failed"));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Shell title={t("login.title")}>
      <form onSubmit={submit} noValidate className="space-y-6">
        <fieldset>
          <legend className="mb-1.5 text-sm font-medium text-ink">{t("login.who")}</legend>
          {users.isLoading ? (
            <div className="h-12 animate-pulse rounded-control bg-elevated" />
          ) : users.isError ? (
            <p className="text-sm text-danger">{t("login.serverDown")}</p>
          ) : (
            <div role="radiogroup" className="grid grid-cols-3 gap-2">
              {users.data!.map((u) => {
                const active = who === u.login;
                return (
                  <button
                    key={u.login}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    onClick={() => { setWho(u.login); setError(null); pwdRef.current?.querySelector("input")?.focus(); }}
                    className={cn(
                      "h-12 rounded-control border text-[15px] font-medium",
                      "transition-[background-color,border-color,color] duration-150 ease-standard",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
                      active
                        ? "border-primary bg-primary text-on-primary"
                        : "border-line bg-surface text-ink hover:bg-elevated",
                    )}
                  >
                    {u.name}
                  </button>
                );
              })}
            </div>
          )}
        </fieldset>

        <div ref={pwdRef}>
          <PasswordField id="password" label={t("login.password")} value={password} onChange={(v) => { setPassword(v); setError(null); }}
                         autoComplete="current-password" autoFocus={Boolean(who)} invalid={Boolean(error && who)} />
          <p role="alert" className="mt-2 min-h-[20px] text-sm text-danger">{error}</p>
        </div>

        <Button type="submit" className="h-12 w-full" disabled={busy}
                icon={busy ? <LoaderCircle size={18} className="animate-spin" /> : undefined}>
          {t("login.submit")}
        </Button>
        <p className="text-[13px] leading-relaxed text-muted">
          {t("login.forgot")}
        </p>
      </form>
    </Shell>
  );
}

export function SetPasswordScreen({ invite, onDone }: { invite: Invite; onDone: () => void }) {
  const t = useT();
  const users = useQuery({ queryKey: ["crm-users"], queryFn: fetchCrmUsers, staleTime: Infinity });
  const name = users.data?.find((u) => u.login === invite.login)?.name;
  const [p1, setP1] = useState("");
  const [p2, setP2] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (p1.length < MIN_PASSWORD) { setError(t("setpw.min", { n: MIN_PASSWORD })); return; }
    if (p1 !== p2) { setError(t("setpw.mismatch")); return; }
    setBusy(true);
    setError(null);
    try {
      await setPasswordByInvite(invite.login, invite.token, p1);
      saveLastLogin(invite.login);
      onDone();
    } catch (err: any) {
      setError(err?.message || t("setpw.failed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Shell title={name ? t("setpw.titleNamed", { name }) : t("setpw.title")}
           subtitle={t("setpw.subtitle")}>
      <form onSubmit={submit} noValidate className="space-y-5">
        <PasswordField id="new" label={t("setpw.label", { n: MIN_PASSWORD })} value={p1}
                       onChange={(v) => { setP1(v); setError(null); }} autoComplete="new-password" autoFocus />
        <PasswordField id="repeat" label={t("setpw.repeat")} value={p2} onChange={(v) => { setP2(v); setError(null); }}
                       autoComplete="new-password" invalid={Boolean(error)} />
        <p role="alert" className="min-h-[20px] text-sm text-danger">{error}</p>
        <Button type="submit" className="h-12 w-full" disabled={busy}
                icon={busy ? <LoaderCircle size={18} className="animate-spin" /> : undefined}>
          {t("setpw.submit")}
        </Button>
      </form>
    </Shell>
  );
}
