import { useState, type FormEvent } from "react";
import { LoaderCircle, LogOut } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { changePassword, logout, MIN_PASSWORD } from "@/lib/auth";
import { useT } from "@/lib/i18n";

// «Аккаунт» (вошла по паролю в браузере): кто вошёл, сменить пароль, выйти.
export function AccountScreen({ name }: { name: string }) {
  const t = useT();
  const qc = useQueryClient();
  const [oldP, setOldP] = useState("");
  const [p1, setP1] = useState("");
  const [p2, setP2] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (p1.length < MIN_PASSWORD) { setMsg({ ok: false, text: t("acc.newMin", { n: MIN_PASSWORD }) }); return; }
    if (p1 !== p2) { setMsg({ ok: false, text: t("acc.newMismatch") }); return; }
    setBusy(true);
    setMsg(null);
    try {
      await changePassword(oldP, p1);
      setOldP(""); setP1(""); setP2("");
      setMsg({ ok: true, text: t("acc.changed") });
    } catch (err: any) {
      setMsg({ ok: false, text: err?.message || t("acc.changeFailed") });
    } finally {
      setBusy(false);
    }
  }

  async function onLogout() {
    try { await logout(); } catch { /* кука всё равно истечёт */ }
    qc.resetQueries({ queryKey: ["me"] });
  }

  return (
    <div className="space-y-4 px-4 py-4">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-xl text-ink">{t("nav.account")}</h1>
          <p className="text-sm text-muted">{t("acc.signedInAs", { name })}</p>
        </div>
        <Button variant="secondary" size="sm" icon={<LogOut size={16} />} onClick={onLogout}>{t("acc.logout")}</Button>
      </header>

      <Card className="p-4">
        <h2 className="text-base text-ink">{t("acc.changePassword")}</h2>
        <form onSubmit={submit} noValidate className="mt-3 space-y-3">
          <label className="block">
            <span className="mb-1 block text-sm text-muted">{t("acc.current")}</span>
            <Input type="password" value={oldP} onChange={(e) => setOldP(e.target.value)} autoComplete="current-password" />
          </label>
          <label className="block">
            <span className="mb-1 block text-sm text-muted">{t("acc.new", { n: MIN_PASSWORD })}</span>
            <Input type="password" value={p1} onChange={(e) => setP1(e.target.value)} autoComplete="new-password" />
          </label>
          <label className="block">
            <span className="mb-1 block text-sm text-muted">{t("acc.newRepeat")}</span>
            <Input type="password" value={p2} onChange={(e) => setP2(e.target.value)} autoComplete="new-password" />
          </label>
          {msg && <p role="status" className={msg.ok ? "text-sm text-success" : "text-sm text-danger"}>{msg.text}</p>}
          <Button type="submit" disabled={busy || !oldP || !p1}
                  icon={busy ? <LoaderCircle size={16} className="animate-spin" /> : undefined}>
            {t("common.save")}
          </Button>
        </form>
      </Card>
    </div>
  );
}
