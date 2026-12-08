import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Send, Loader2, MoreHorizontal, MessageCircle, Star, StarOff, Ban, RotateCcw, Hand, X, Copy, Check } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { StageBadge } from "@/components/ui/StageBadge";
import { cn } from "@/lib/cn";
import { ApiError, fetchDuplicates, fetchLeadDetail, leadActions, mergeLead, sendMessage } from "@/lib/api";
import { escalateLabel, formatPhone, initials, isTelegramLead, profileLine, socialUrl } from "@/lib/format";
import { useMediaQuery, WIDE } from "@/lib/useMediaQuery";
import { useT } from "@/lib/i18n";
import type { LeadDetail, LeadDuplicate, LeadMode, LeadPhoto, TimelineItem } from "@/lib/types";
import { LeadSide, OwnerPicker } from "./LeadSide";
import { QuickActions } from "./QuickActions";
import { useTourCardTab } from "@/features/tour/Tour";
import { OutcomeDialog } from "@/features/calls/callUi";
import { Timeline } from "./Timeline";

// Аватар лида = последнее по дате фото с вердиктом «Проверено» (ok). Иначе null → инициалы.
function verifiedAvatar(photos: LeadPhoto[]): string | null {
  const ok = photos
    .filter((p) => p.verdict === "ok" && p.url)
    .sort((a, b) => (b.receivedAt || "").localeCompare(a.receivedAt || ""));
  return ok[0]?.url ?? null;
}

interface Props {
  phone: string;
  onBack: () => void;
  embedded?: boolean;   // компьютер: карточка справа от списка — без «назад»
  compact?: boolean;    // узкая панель поверх таблицы/воронки: переписка и «О нём» вкладками
}

// Карточка лида: шапка (кто он, кто ведёт), переписка с полем ответа/заметки, анкета.
// Обновляется сама каждые 10 секунд — видно, что бот ответил.
export function LeadCard({ phone, onBack, embedded, compact }: Props) {
  const t = useT();
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["lead", phone],
    queryFn: () => fetchLeadDetail(phone),
    refetchInterval: 10_000,
  });

  return (
    <div className="flex h-full flex-col bg-paper">
      {isPending ? (
        <>
          <BareHeader onBack={embedded ? undefined : onBack} />
          <CardSkeleton />
        </>
      ) : isError || !data ? (
        <>
          <BareHeader onBack={embedded ? undefined : onBack} onClose={embedded ? onBack : undefined} />
          <EmptyState title={t("common.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => refetch()}>{t("common.retry")}</Button>} />
        </>
      ) : (
        <LeadCardInner key={data.phone} detail={data} embedded={embedded} compact={compact} onBack={embedded ? undefined : onBack}
                       onClose={embedded ? onBack : undefined} />
      )}
    </div>
  );
}

function BareHeader({ onBack, onClose }: { onBack?: () => void; onClose?: () => void }) {
  const t = useT();
  return (
    <header className="flex h-[60px] items-center border-b border-line px-2">
      {onBack && <BackButton onBack={onBack} />}
      {onClose && (
        <button onClick={onClose} aria-label={t("common.close")}
                className="ml-auto grid h-9 w-9 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink">
          <X size={18} />
        </button>
      )}
    </header>
  );
}

// Телефон лида с кнопкой «скопировать» (в шапке карточки)
function PhoneCopy({ text }: { text: string }) {
  const t = useT();
  const [done, setDone] = useState(false);
  const copy = () => {
    navigator.clipboard?.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1500); }).catch(() => undefined);
  };
  return (
    <button onClick={copy} title={t("card.copyPhone")}
            className="inline-flex items-center gap-1 text-[13px] text-ink tabnums hover:text-primary">
      {text}
      {done ? <Check size={13} className="text-success" /> : <Copy size={13} className="text-muted" />}
    </button>
  );
}

function BackButton({ onBack }: { onBack: () => void }) {
  const t = useT();
  return (
    <button onClick={onBack} aria-label={t("common.back")}
            className="grid h-10 w-10 shrink-0 place-items-center rounded-control text-ink hover:bg-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
      <ArrowLeft size={20} />
    </button>
  );
}

type Confirm = null | "client" | "stop" | { optOutText: string };

function LeadCardInner({ detail, embedded, compact, onBack, onClose }: {
  detail: LeadDetail; embedded?: boolean; compact?: boolean; onBack?: () => void; onClose?: () => void;
}) {
  const t = useT();
  const wide = useMediaQuery(WIDE) && Boolean(embedded) && !compact;
  const qc = useQueryClient();
  const phone = detail.phone;
  const key = ["lead", phone];
  const [tab, setTab] = useState<"chat" | "profile">("chat");
  useTourCardTab(setTab);   // инструкция по CRM показывает «О нем» или переписку
  const [confirm, setConfirm] = useState<Confirm>(null);
  const [outcomeOpen, setOutcomeOpen] = useState(false);

  const optimistic = (mutationFn: () => Promise<unknown>, patch: Partial<LeadDetail>) => ({
    mutationFn,
    onMutate: async () => {
      await qc.cancelQueries({ queryKey: key });
      const prev = qc.getQueryData<LeadDetail>(key);
      if (prev) qc.setQueryData<LeadDetail>(key, { ...prev, ...patch });
      return { prev };
    },
    onError: (_e: unknown, _v: void, ctx: { prev?: LeadDetail } | undefined) => {
      if (ctx?.prev) qc.setQueryData(key, ctx.prev);
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: key });
      qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });

  // лид ждет дольше 12 ч: бот на старое сам не ответит — подсказать написать самой (2026-12-08)
  const [oldWait, setOldWait] = useState(false);
  const takeoverM = useMutation({ ...optimistic(() => leadActions.takeover(phone), { mode: "manual" }), onSuccess: () => setOldWait(false) });
  const releaseM = useMutation({
    ...optimistic(() => leadActions.release(phone), { mode: "auto", escalateReason: null }),
    onSuccess: (r: unknown) => setOldWait((r as { waiting?: string } | undefined)?.waiting === "viejo"),
  });
  const stopM = useMutation(optimistic(() => leadActions.stop(phone), { doNotContact: true }));
  const resumeM = useMutation(optimistic(() => leadActions.resume(phone), { doNotContact: false, mode: "auto" }));
  const wlAddM = useMutation(optimistic(() => leadActions.addWhitelist(phone), { isClient: true }));
  const wlRemoveM = useMutation(optimistic(() => leadActions.removeWhitelist(phone), { isClient: false }));
  const noteM = useMutation({
    mutationFn: (text: string) => leadActions.addNote(phone, text),
    onSettled: () => qc.invalidateQueries({ queryKey: key }),
  });

  // Ручная отправка: сразу видно в переписке («отправляется»), бот замолкает (ручной режим).
  // 409 — лид просил не писать: спрашиваем в своём окне и шлём с override.
  const sendM = useMutation({
    mutationFn: async ({ text, override }: { text: string; override?: boolean }) => {
      try {
        return await sendMessage(phone, text, override);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) setConfirm({ optOutText: text });
        throw e;
      }
    },
    onMutate: async ({ text }) => {
      setOldWait(false);                      // написала сама — подсказка больше не нужна
      await qc.cancelQueries({ queryKey: key });
      const prev = qc.getQueryData<LeadDetail>(key);
      if (prev) {
        const item: TimelineItem = {
          kind: "message", id: `tmp-${prev.timeline.length}`, sender: "manager", author: null,
          direction: "outbound", text, createdAt: new Date().toISOString(), status: "sending",
        };
        qc.setQueryData<LeadDetail>(key, { ...prev, mode: "manual", timeline: [...prev.timeline, item] });
      }
      return { prev };
    },
    onError: (_e, _v, ctx) => { if (ctx?.prev) qc.setQueryData(key, ctx.prev); },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: key });
      qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });

  const busy = [takeoverM, releaseM, stopM, resumeM, wlAddM, wlRemoveM].some((m) => m.isPending);
  const onMode = (m: LeadMode) => {
    if (m === detail.mode || busy) return;
    (m === "manual" ? takeoverM : releaseM).mutate();
  };

  const name = detail.name || detail.whatsappName || t("common.noName");
  const avatarUrl = verifiedAvatar(detail.photos);
  const facts = [profileLine(detail), detail.maritalStatus].filter(Boolean).join(", ");
  const reason = escalateLabel(detail.escalateReason);
  const isTg = isTelegramLead(phone);
  const chatLink = isTg ? detail.telegramUrl ?? null : `https://wa.me/${phone.replace(/\D/g, "")}`;
  const contactPhone = isTg ? detail.contactPhone : formatPhone(phone);
  // «Отвечает бот / Отвечает человек» длинное: на телефоне и в узкой панели — отдельной строкой под именем
  const switchRow = !embedded || Boolean(compact);

  const chat = (
    <Chat
      detail={detail}
      onSend={(text, restore) => sendM.mutate({ text }, { onError: restore })}
      onNote={(text) => noteM.mutate(text)}
      sending={sendM.isPending}
    />
  );

  return (
    <>
      <header data-tour="card-head" className={cn("border-b border-line bg-paper", embedded ? "px-5 py-3" : "px-2 py-2")}>
        <div className="flex items-center gap-3">
          {onBack && <BackButton onBack={onBack} />}
          {avatarUrl ? (
            <img src={avatarUrl} alt="" className="hidden h-10 w-10 shrink-0 rounded-full object-cover sm:block" />
          ) : (
            <span className="hidden h-10 w-10 shrink-0 place-items-center rounded-full bg-elevated font-display text-[13px] font-semibold text-muted sm:grid">
              {initials(detail.name || detail.whatsappName, phone)}
            </span>
          )}
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-[17px] font-semibold text-ink">{name}</h1>
            {facts && <p className="truncate text-[13px] text-muted">{facts}</p>}
            {switchRow && <div className="mt-1"><StageBadge stage={detail.funnelStage} label={detail.funnelStageLabel} /></div>}
          </div>
          {!switchRow && <StageBadge stage={detail.funnelStage} label={detail.funnelStageLabel} />}
          {!detail.doNotContact && !switchRow && <ModeSwitch mode={detail.mode} disabled={busy} onChange={onMode} />}
          <Menu
            isClient={detail.isClient} stopped={detail.doNotContact}
            onClient={() => (detail.isClient ? wlRemoveM.mutate() : setConfirm("client"))}
            onStop={() => (detail.doNotContact ? resumeM.mutate() : setConfirm("stop"))}
          />
          {onClose && (
            <button onClick={onClose} aria-label={t("common.close")}
                    className="grid h-9 w-9 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
              <X size={18} />
            </button>
          )}
        </div>
        {/* кто он и как связаться: телефон, написать, кто ведет (раньше телефон был внизу колонки, «Написать» в меню) */}
        <div className={cn("mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1.5", embedded && !switchRow ? "pl-[52px]" : "px-1")}>
          {contactPhone && <PhoneCopy text={contactPhone} />}
          {chatLink && (
            <a href={chatLink} target="_blank" rel="noreferrer"
               className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline">
              <MessageCircle size={14} /> {t("card.writeIn", { app: isTg ? "Telegram" : "WhatsApp" })}
            </a>
          )}
          {/* на телефоне «Ведет» во вкладке «О нем»: шапка короче, переписке больше места */}
          {!switchRow && <OwnerPicker lead={detail} />}
          <QuickActions lead={detail} />
        </div>
        {!detail.doNotContact && switchRow && (
          <div className="mt-2"><ModeSwitch full mode={detail.mode} disabled={busy} onChange={onMode} /></div>
        )}
      </header>

      {detail.doNotContact ? (
        <Notice tone="danger" text={t("card.stopped")}
                action={<Button size="sm" variant="secondary" icon={<RotateCcw size={15} />} disabled={busy}
                                onClick={() => resumeM.mutate()}>{t("card.resume")}</Button>} />
      ) : reason ? (
        <Notice tone="danger" icon={<Hand size={15} />} text={t("card.handed", { reason })}
                action={<div className="flex shrink-0 items-center gap-2">
                  {chatLink && <a href={chatLink} target="_blank" rel="noreferrer"
                                  className="inline-flex h-8 items-center rounded-control border border-line bg-surface px-3 text-[13px] font-medium text-ink hover:border-ink/25">
                    {t("card.writeIn", { app: isTg ? "Telegram" : "WhatsApp" })}</a>}
                  {detail.mode === "manual" && <Button size="sm" variant="secondary" disabled={busy} onClick={() => releaseM.mutate()}>{t("card.backToBot")}</Button>}
                </div>} />
      ) : null}
      {oldWait && detail.mode === "auto" && (
        <Notice tone="danger" icon={<Hand size={15} />} text={t("card.oldWait")}
                action={<button onClick={() => setOldWait(false)} aria-label={t("common.close")} className="text-danger/70 hover:text-danger"><X size={16} /></button>} />
      )}
      {detail.isTest && <TestResetNotice phone={phone} onDone={onClose ?? onBack} />}
      {detail.fotoPendiente && <PhotoReviewNotice phone={phone} photos={detail.photos} />}
      {detail.redPendiente && !detail.doNotContact && <RedSocialNotice phone={phone} red={detail.redPendiente} />}
      <DuplicateNotice phone={phone} />
      {detail.pendingOutcome && !wide && tab === "chat" && (
        <Notice tone="danger" text={t("card.pendingOutcome")}
                action={<Button size="sm" onClick={() => setOutcomeOpen(true)}>{t("call.markOutcomeFull")}</Button>} />
      )}
      <OutcomeDialog phone={phone} open={outcomeOpen} onOpenChange={setOutcomeOpen} />

      {wide ? (
        <div className="flex min-h-0 flex-1">
          <section className="flex min-w-0 flex-1 flex-col">{chat}</section>
          <aside className="w-[340px] shrink-0 overflow-y-auto border-l border-line px-5 py-4">
            <LeadSide lead={detail} />
          </aside>
        </div>
      ) : (
        <>
          <div role="tablist" className="flex border-b border-line px-2">
            {([["chat", "card.tabChat"], ["profile", "card.tabProfile"]] as const).map(([id, labelKey]) => (
              <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
                      data-tour={id === "profile" ? "card-tab-profile" : undefined}
                      className={cn("relative h-11 px-4 text-[14px] font-medium transition-colors duration-150 ease-standard",
                                    tab === id ? "text-ink" : "text-muted hover:text-ink")}>
                {t(labelKey)}
                {tab === id && <span className="absolute inset-x-3 bottom-0 h-0.5 rounded-full bg-primary" />}
              </button>
            ))}
          </div>
          {tab === "chat" ? chat : (
            <div className="flex-1 overflow-y-auto px-4 py-4"><LeadSide lead={detail} roomy showOwner={switchRow} /></div>
          )}
        </>
      )}

      <ConfirmDialog
        open={confirm === "client"} onOpenChange={(o) => !o && setConfirm(null)}
        title={t("card.toClientsTitle")} description={t("card.toClientsDesc")}
        confirmLabel={t("card.toClients")} onConfirm={() => { setConfirm(null); wlAddM.mutate(); }}
      />
      <ConfirmDialog
        open={confirm === "stop"} onOpenChange={(o) => !o && setConfirm(null)} danger
        title={t("card.stopTitle")} description={t("card.stopDesc")}
        confirmLabel={t("card.stopConfirm")} onConfirm={() => { setConfirm(null); stopM.mutate(); }}
      />
      <ConfirmDialog
        open={typeof confirm === "object" && confirm !== null} onOpenChange={(o) => !o && setConfirm(null)} danger
        title={t("card.optOutTitle")} description={t("card.optOutDesc")}
        confirmLabel={t("common.send")}
        onConfirm={() => {
          if (typeof confirm === "object" && confirm) sendM.mutate({ text: confirm.optOutText, override: true });
          setConfirm(null);
        }}
      />
    </>
  );
}

// Вместо фото прислал Instagram — бот ждёт одобрения (решение 2026-11-27): «Подходит» — бот продолжает переписку,
// «Попросить фото» — бот просит фото. Те же действия, что кнопки в Telegram.
function RedSocialNotice({ phone, red }: { phone: string; red: string }) {
  const t = useT();
  const qc = useQueryClient();
  const url = socialUrl(red);
  const m = useMutation({
    mutationFn: (accion: "ok" | "foto") => leadActions.redSocial(phone, accion),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["lead", phone] });
      qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });
  const failed = m.isError || m.data?.status === "error";
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line bg-accent-bg px-4 py-2 text-[14px] font-medium text-accent-ink">
      <span className="min-w-0 basis-full break-words sm:basis-0 sm:flex-1">{failed ? t("card.redError") : t("card.redWait", { red })}</span>
      <div className="flex w-full items-center gap-2 sm:w-auto">
        {url && (
          <a href={url} target="_blank" rel="noreferrer" className="mr-auto text-[13px] font-medium underline underline-offset-2 sm:mr-1">
            {t("card.redProfile")}
          </a>
        )}
        <Button size="sm" variant="secondary" disabled={m.isPending} onClick={() => m.mutate("foto")}
                className={url ? undefined : "ml-auto sm:ml-0"}>{t("card.redFoto")}</Button>
        <Button size="sm" disabled={m.isPending} onClick={() => m.mutate("ok")}>
          {m.isPending ? <Loader2 size={15} className="animate-spin" /> : t("card.redOk")}
        </Button>
      </div>
    </div>
  );
}

// Фото пограничное (проверка засомневалась), бот ждет решения человека (2026-12-07: алерт с кнопками до Риты не
// дошел, в CRM кнопок не было, чат вернули боту, и он стал снова просить фото). Те же три кнопки, что в Telegram.
function PhotoReviewNotice({ phone, photos }: { phone: string; photos: LeadPhoto[] }) {
  const t = useT();
  const qc = useQueryClient();
  const [ask, setAsk] = useState(false);
  const m = useMutation({
    mutationFn: (accion: "ok" | "otra" | "no") => leadActions.photoReview(phone, accion),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["lead", phone] });
      qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });
  const photo = [...photos].filter((p) => p.verdict === "manual" && p.url)
    .sort((a, b) => (b.receivedAt || "").localeCompare(a.receivedAt || ""))[0];
  const failed = m.isError || m.data?.status === "error";
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-line bg-accent-bg px-4 py-2 text-[14px] font-medium text-accent-ink">
      {photo?.url && (
        <a href={photo.url} target="_blank" rel="noreferrer" className="shrink-0">
          <img src={photo.url} alt="" className="h-12 w-12 rounded-control object-cover" />
        </a>
      )}
      <span className="min-w-0 flex-1 basis-40">{failed ? t("card.photoReviewError") : t("card.photoReview")}</span>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" disabled={m.isPending} onClick={() => setAsk(true)}>{t("card.photoNo")}</Button>
        <Button size="sm" variant="secondary" disabled={m.isPending} onClick={() => m.mutate("otra")}>{t("card.photoOther")}</Button>
        <Button size="sm" disabled={m.isPending} onClick={() => m.mutate("ok")}>
          {m.isPending ? <Loader2 size={15} className="animate-spin" /> : t("card.photoOk")}
        </Button>
      </div>
      <ConfirmDialog open={ask} onOpenChange={setAsk} danger title={t("card.photoNoTitle")} description={t("card.photoNoDesc")}
                     confirmLabel={t("card.photoNo")} onConfirm={() => { setAsk(false); m.mutate("no"); }} />
    </div>
  );
}

// Тестовый чат (наши номера, 2026-12-02: «сделай удобно Рите сбрасывать историю, понятно где-то»): сброс
// с подтверждением. После сброса лида больше нет, карточка закрывается. Сервер сбрасывает только тестовые номера.
function TestResetNotice({ phone, onDone }: { phone: string; onDone?: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const [ask, setAsk] = useState(false);
  const m = useMutation({
    mutationFn: () => leadActions.resetTest(phone),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ["lead", phone] });
      for (const k of ["leads", "pipeline", "deals", "calls", "tasks"]) qc.invalidateQueries({ queryKey: [k] });
      if (onDone) onDone(); else window.location.search = "";
    },
  });
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-elevated px-4 py-2 text-[14px] text-ink">
        <span className="min-w-0 flex-1">{m.isError ? t("card.resetTestFailed") : t("card.testNotice")}</span>
        <Button size="sm" variant="secondary" icon={m.isPending ? <Loader2 size={15} className="animate-spin" /> : <RotateCcw size={15} />}
                disabled={m.isPending} onClick={() => setAsk(true)}>{t("card.resetTest")}</Button>
      </div>
      <ConfirmDialog open={ask} onOpenChange={setAsk} danger
                     title={t("card.resetTestTitle")} description={t("card.resetTestDesc")}
                     confirmLabel={t("card.resetTest")} onConfirm={() => { setAsk(false); m.mutate(); }} />
    </>
  );
}

// «Похоже, это тот же человек» (документ Риты, 2026-11-28): написал и в Telegram, и с телефона.
// «Объединить» — вся история второй карточки переезжает сюда, вторая исчезает из списков.
function DuplicateNotice({ phone }: { phone: string }) {
  const t = useT();
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["duplicates", phone], queryFn: () => fetchDuplicates(phone), staleTime: 60_000 });
  const [ask, setAsk] = useState<LeadDuplicate | null>(null);
  const m = useMutation({
    mutationFn: (other: string) => mergeLead(phone, other),
    onSuccess: (main) => {
      // осталась другая карточка (Telegram) — открываем ее
      if (main && main !== phone) { window.location.search = `?lead=${encodeURIComponent(main)}`; return; }
      qc.invalidateQueries({ queryKey: ["duplicates"] }); qc.invalidateQueries({ queryKey: ["lead", phone] });
      qc.invalidateQueries({ queryKey: ["leads"] }); qc.invalidateQueries({ queryKey: ["pipeline"] });
      qc.invalidateQueries({ queryKey: ["deals"] });
    },
  });
  const d = data?.[0];
  if (!d) return null;
  const who = `${d.name || t("common.lead")}${d.age ? `, ${d.age}` : ""} (${d.channel === "telegram" ? "Telegram" : "WhatsApp"}, ${d.stageLabel})`;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-accent-bg px-4 py-2 text-[14px] text-accent-ink">
        <span className="min-w-0 flex-1">{t("dup.text", { who, why: d.reasonText })}</span>
        <Button size="sm" variant="secondary" disabled={m.isPending} onClick={() => setAsk(d)}>
          {m.isPending ? <Loader2 size={15} className="animate-spin" /> : t("dup.merge")}
        </Button>
      </div>
      <ConfirmDialog open={ask !== null} onOpenChange={(o) => !o && setAsk(null)}
                     title={t("dup.confirm", { who })} confirmLabel={t("dup.merge")}
                     onConfirm={() => { if (ask) m.mutate(ask.phone); setAsk(null); }} />
    </>
  );
}

function Notice({ tone, text, icon, action }: { tone: "danger"; text: string; icon?: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className={cn("flex flex-wrap items-center gap-2 border-b border-line px-4 py-2 text-[14px] font-medium",
                       tone === "danger" && "bg-danger-bg text-danger")}>
      {icon}
      <span className="min-w-0 flex-1">{text}</span>
      {action}
    </div>
  );
}

// Кто отвечает лиду: бот или человек (бот в этом чате молчит). Словами — «Бот / Вручную» было непонятно (2026-11-27).
function ModeSwitch({ mode, disabled, onChange, full }: { mode: LeadMode; disabled?: boolean; onChange: (m: LeadMode) => void; full?: boolean }) {
  const t = useT();
  return (
    <div role="radiogroup" aria-label={t("card.whoReplies")} data-tour="card-mode" className={cn("flex shrink-0 rounded-control bg-elevated p-0.5", full && "w-full")}>
      {([["auto", "card.modeBot", "card.modeBotHint"], ["manual", "card.modeMe", "card.modeMeHint"]] as const).map(([m, labelKey, hintKey]) => (
        <button key={m} role="radio" aria-checked={mode === m} disabled={disabled} onClick={() => onChange(m)} title={t(hintKey)}
                className={cn(
                  "h-8 rounded-[0.5rem] px-2.5 text-[13px] font-semibold sm:px-3 transition-colors duration-150 ease-standard",
                  full && "flex-1",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:opacity-60",
                  mode === m ? (m === "auto" ? "bg-surface text-primary shadow-soft" : "bg-primary text-on-primary shadow-soft")
                             : "text-muted hover:text-ink",
                )}>
          <span className="inline-flex items-center justify-center gap-1">{mode === m && <Check size={13} />}{t(labelKey)}</span>
        </button>
      ))}
    </div>
  );
}

function Menu({ isClient, stopped, onClient, onStop }: {
  isClient: boolean; stopped: boolean;
  onClient: () => void; onStop: () => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", close); };
  }, [open]);
  const item = "flex h-10 w-full items-center gap-2.5 rounded-[0.5rem] px-3 text-left text-[14px] text-ink hover:bg-elevated";
  return (
    <div ref={ref} className="relative">
      <button aria-label={t("nav.more")} aria-expanded={open} onClick={() => setOpen((o) => !o)} data-tour="card-menu"
              className="grid h-9 w-9 place-items-center rounded-control text-muted hover:bg-elevated hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
        <MoreHorizontal size={20} />
      </button>
      {open && (
        <div role="menu" className="absolute right-0 top-11 z-30 w-60 rounded-card border border-line bg-surface p-1 shadow-lift">
          <button role="menuitem" className={item} onClick={() => { setOpen(false); onClient(); }}>
            {isClient ? <StarOff size={16} className="text-muted" /> : <Star size={16} className="text-muted" />}
            {isClient ? t("card.removeClient") : t("card.toClients")}
          </button>
          <button role="menuitem" className={cn(item, !stopped && "text-danger")} onClick={() => { setOpen(false); onStop(); }}>
            {stopped ? <RotateCcw size={16} className="text-muted" /> : <Ban size={16} />}
            {stopped ? t("card.writeAgain") : t("card.stopWriting")}
          </button>
        </div>
      )}
    </div>
  );
}

// Переписка: открывается на последнем сообщении; новые — прокручивает вниз, если ты и так внизу.
function Chat({ detail, onSend, onNote, sending }: {
  detail: LeadDetail; onSend: (text: string, restore: () => void) => void; onNote: (text: string) => void; sending: boolean;
}) {
  const t = useT();
  const scroller = useRef<HTMLDivElement>(null);
  const first = useRef(true);
  const count = detail.timeline.length;
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 160;
    if (first.current || nearBottom) el.scrollTop = el.scrollHeight;
    first.current = false;
  }, [count]);

  return (
    <>
      <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto px-4 py-4 lg:px-5">
        {count ? <Timeline items={detail.timeline} photos={detail.photos} phone={detail.phone} /> : <EmptyState title={t("card.noMessages")} />}
      </div>
      <Composer onSend={onSend} onNote={onNote} sending={sending} autoMode={detail.mode === "auto" && !detail.doNotContact} />
    </>
  );
}

// Поле внизу: ответ лиду или заметка для команды. Enter — отправить, Shift+Enter — новая строка.
function Composer({ onSend, onNote, sending, autoMode }: {
  onSend: (text: string, restore: () => void) => void; onNote: (text: string) => void; sending: boolean;
  autoMode?: boolean;   // отвечает бот: отправка переведёт на ручной — говорим об этом в самом поле
}) {
  const t = useT();
  const [mode, setMode] = useState<"reply" | "note">("reply");
  const [text, setText] = useState("");
  const note = mode === "note";
  const submit = () => {
    const value = text.trim();
    if (!value || sending) return;
    if (note) onNote(value);
    else onSend(value, () => setText(value));
    setText("");
  };
  return (
    <div data-tour="composer" className="border-t border-line bg-surface" style={{ paddingBottom: "env(safe-area-inset-bottom)" }}>
      <div className="flex gap-1 px-3 pt-2">
        {([["reply", "composer.reply"], ["note", "composer.note"]] as const).map(([m, labelKey]) => (
          <button key={m} onClick={() => setMode(m)} aria-pressed={mode === m}
                  className={cn("h-7 rounded-control px-3 text-[13px] font-medium transition-colors duration-150 ease-standard",
                                mode === m ? (m === "note" ? "bg-accent-bg text-accent-ink" : "bg-elevated text-ink") : "text-muted hover:text-ink")}>
            {t(labelKey)}
          </button>
        ))}
      </div>
      <div className="flex items-end gap-2 p-2 pt-1.5">
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }}
          rows={1}
          placeholder={note ? t("composer.notePh") : autoMode ? t("composer.autoHint") : t("composer.replyPh")}
          className={cn(
            "max-h-32 min-h-[2.75rem] flex-1 resize-none rounded-control border px-3 py-2.5 text-[15px] text-ink outline-none placeholder:text-muted",
            "focus:ring-2",
            note ? "border-accent/60 bg-accent-bg/60 focus:ring-accent/30" : "border-line bg-paper focus:border-primary/60 focus:ring-primary/20",
          )}
        />
        <Button onClick={submit} disabled={!text.trim() || sending} aria-label={note ? t("composer.saveNote") : t("common.send")}
                className="h-11 px-3">
          {sending ? <Loader2 size={18} className="animate-spin" /> : <Send size={18} />}
        </Button>
      </div>
    </div>
  );
}

function CardSkeleton() {
  return (
    <div className="space-y-3 p-4">
      <Skeleton className="h-14 w-2/3 rounded-2xl" />
      <Skeleton className="ml-auto h-16 w-2/3 rounded-2xl" />
      <Skeleton className="h-12 w-1/2 rounded-2xl" />
    </div>
  );
}
