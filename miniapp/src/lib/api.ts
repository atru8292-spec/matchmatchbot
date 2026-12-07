// HTTP-клиент мини-CRM. Добавляет заголовок Authorization: tma <initData>
// (если открыто внутри Telegram) и разбирает ответы /api/mini/*.
//
// Пока USE_MOCKS=true (Фаза 0) реальные запросы к бэкенду не идут — данные из mock.ts.
// При соединении с API просто выключим USE_MOCKS и включим fetchLeadsApi.
import { tr } from "./i18n";
import { initTelegram } from "./telegram";
import {
  mockAction, mockAddPayment, mockLinkAdd, mockLinkDelete, mockLinkPatch, mockLinks, mockClients, mockDealsBoard, mockDeletePayment, mockPatchDeal, mockEventGuests, mockGetEvent, mockLeadDeals, mockLeadDetail, mockLeads, mockLeadsCsv, mockPastCalls,
  mockPatchFields, mockSetEvent, mockSetOwner, mockStats, USE_MOCKS,
} from "./mock";
import type { FollowupInput, FollowupRule, FollowupSystemText, LeadDuplicate, LeadLinks,
  FunnelStage, PipelineColumn, MonthReport,
  AssigneesResponse, CallOutcome, CallRecord, CallsResponse, TaskItem, DayOfPreview, DayOfRecipientsResponse, DayOfSendResult,
  EventMediaItem, EventSettings, LeadDetail, LeadsPage, LeadsQuery, Stats,
  TestChatRequest, TestChatResponse, TestNumber, TimelineItem, WhitelistClient,
  EventGuests, GuestStatus, NewLeadInput, NewLeadResult, PastCall,
  Deal, DealProduct, DealStatus, DealsBoard, LostReason,
} from "./types";

const BASE = (import.meta as any).env?.VITE_API_BASE ?? "/api/mini";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
    onUnauthorized(status);
  }
}

// Авторизация: внутри Telegram — подписанный initData; в браузере — кука сессии входа по паролю
// (её шлёт сам браузер, same-origin) + X-MM-CRM: 1 (без него сервер не примет изменения по куке — CSRF).
export function authHeaders(): Record<string, string> {
  const { initDataRaw } = initTelegram();
  const h: Record<string, string> = { "X-MM-CRM": "1" };
  if (initDataRaw) h["Authorization"] = `tma ${initDataRaw}`;
  return h;
}

// Сессия в браузере кончилась (401) — App покажет экран входа.
export const UNAUTHORIZED_EVENT = "mm:unauthorized";
function onUnauthorized(status: number): void {
  if (status === 401 && !initTelegram().isTelegram) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
}

async function apiFetch<T>(path: string, params?: Record<string, unknown>): Promise<T> {
  const url = new URL(BASE + path, window.location.origin);
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v == null) continue;
    if (Array.isArray(v)) v.forEach((item) => url.searchParams.append(k, String(item)));
    else url.searchParams.set(k, String(v));
  }
  const headers: Record<string, string> = {};
  Object.assign(headers, authHeaders());

  const res = await fetch(url.toString(), { headers });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json())?.detail ?? detail;
    } catch { /* тело не JSON — оставляем statusText */ }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

// Мутация (POST/DELETE) с JSON-телом. Заголовок авторизации — как в apiFetch.
async function apiSend<T>(path: string, method: "POST" | "PUT" | "PATCH" | "DELETE", body?: unknown): Promise<T> {
  const url = new URL(BASE + path, window.location.origin);
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  Object.assign(headers, authHeaders());

  const res = await fetch(url.toString(), {
    method, headers, body: body != null ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json())?.detail ?? detail;
    } catch { /* не JSON */ }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export async function fetchLeads(q: LeadsQuery): Promise<LeadsPage> {
  if (USE_MOCKS) {
    // небольшая задержка — увидеть скелетоны в dev
    await new Promise((r) => setTimeout(r, 250));
    return mockLeads(q);
  }
  return apiFetch<LeadsPage>("/leads", {
    stage: q.stage, mode: q.mode, search: q.search, sort: q.sort,
    limit: q.limit, offset: q.offset, view: q.view, owner: q.owner, clients: q.clients ? 1 : undefined,
    source: q.filters?.source, city: q.filters?.city, ageMin: q.filters?.ageMin, ageMax: q.filters?.ageMax,
    callSoon: q.filters?.callSoon ? 1 : undefined, taskOverdue: q.filters?.taskOverdue ? 1 : undefined,
    archive: q.archive ? 1 : undefined,
  });
}

export async function fetchLeadFilterOptions(): Promise<{ cities: string[]; sources: { code: string; label: string }[] }> {
  if (USE_MOCKS) return { cities: ["CDMX", "Puebla", "Monterrey", "Guadalajara"], sources: mockLinks().links.map((l) => ({ code: l.code, label: l.label })) };
  return apiFetch("/leads/filters");
}

// Ручная отправка сообщения лиду (от имени Anna). Возврат — созданное сообщение
// (kind=message, status sent|failed) + delivered/tookOver.
export interface SendResult {
  message: TimelineItem;
  delivered: boolean;
  tookOver: boolean;
}
// override=true — Аня подтвердила отправку лиду с do_not_contact (opt-out). Без него
// бэкенд отдаёт 409 (ApiError), UI показывает предупреждение и переспрашивает.
export async function sendMessage(phone: string, text: string, override = false): Promise<SendResult> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 400));
    return {
      message: {
        kind: "message", id: `msg-mock-${text.length}`, sender: "manager",
        direction: "outbound", text, createdAt: new Date().toISOString(), status: "sent",
      },
      delivered: true, tookOver: false,
    };
  }
  return apiSend<SendResult>(`/lead/${enc(phone)}/message`, "POST", { text, override });
}

export async function fetchLeadDetail(phone: string): Promise<LeadDetail> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 200));
    const detail = mockLeadDetail(phone);
    if (!detail) throw new ApiError(404, "Лид не найден");
    return detail;
  }
  // Факты и таймлайн — раздельные эндпоинты (/lead + /history), собираем в LeadDetail.
  const p = encodeURIComponent(phone);
  const [facts, history] = await Promise.all([
    apiFetch<Omit<LeadDetail, "timeline">>(`/lead/${p}`),
    apiFetch<{ timeline: LeadDetail["timeline"] }>(`/lead/${p}/history`),
  ]);
  return { ...facts, timeline: history.timeline };
}

// ===== Действия с карточки (мутации). В USE_MOCKS — no-op resolve (оффлайн-дев). =====
const enc = (phone: string) => encodeURIComponent(phone);

// Язык из переключателя RU/EN — им же бот «Лиды» пишет этому человеку в Telegram (2026-12-02). Сбой не мешает CRM.
export function saveMyLang(lang: "ru" | "en"): void {
  if (USE_MOCKS) return;
  apiSend("/me/lang", "PUT", { lang }).catch(() => undefined);
}

export const leadActions = {
  takeover: (phone: string) => post(`/lead/${enc(phone)}/takeover`),
  release: (phone: string) => post(`/lead/${enc(phone)}/release`),
  stop: (phone: string) => post(`/lead/${enc(phone)}/stop`),
  resume: (phone: string) => post(`/lead/${enc(phone)}/resume`),
  addNote: (phone: string, text: string) => post(`/lead/${enc(phone)}/notes`, { text }),
  addWhitelist: (phone: string, reason?: string) => post(`/lead/${enc(phone)}/whitelist`, { reason }),
  removeWhitelist: (phone: string) => del(`/lead/${enc(phone)}/whitelist`),
  // вместо фото прислал Instagram, бот ждёт одобрения: «Подходит» / «Попросить фото» (2026-11-27)
  redSocial: (phone: string, accion: "ok" | "foto") =>
    post(`/lead/${enc(phone)}/red-social/${accion}`) as Promise<{ status?: string }>,
  // тестовый чат с чистого листа: переписка, анкета, фото, сделки, звонок в календаре (2026-12-02)
  resetTest: (phone: string) => post(`/lead/${enc(phone)}/reset-test`),
  // пограничное фото: те же кнопки, что в Telegram (2026-12-07)
  photoReview: (phone: string, accion: "ok" | "otra" | "no") =>
    post(`/lead/${enc(phone)}/photo-review/${accion}`) as Promise<{ status?: string }>,
};

function post(path: string, body?: unknown) {
  if (USE_MOCKS) { mockAction(path); return Promise.resolve({ ok: true }); }
  return apiSend(path, "POST", body);
}
function del(path: string) {
  if (USE_MOCKS) { mockAction(path); return Promise.resolve({ ok: true }); }
  return apiSend(path, "DELETE");
}

// ===== Экран «Клиенты» (whitelist) =====
// Поиск на сервере: клиентов тысячи, а номер может лежать как wa_52… или wa_521…
// (бэкенд ищет по последним 10 цифрам). total — сколько всего под поиском.
export type ClientsKind = "clients" | "contacts";
export interface ClientsPage { clients: WhitelistClient[]; total: number; counts?: Record<ClientsKind, number> }

export async function fetchClients(search = "", kind?: ClientsKind, limit = 200): Promise<ClientsPage> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 200));
    const all = mockClients();
    const pick = all.filter((c) => !kind || (kind === "contacts") === (c.reason === "personal_contact"));
    return { clients: pick, total: pick.length,
             counts: { clients: all.filter((c) => c.reason !== "personal_contact").length, contacts: all.filter((c) => c.reason === "personal_contact").length } };
  }
  const r = await apiFetch<{ clients: WhitelistClient[]; total?: number; counts?: Record<ClientsKind, number> }>(
    "/whitelist", { search: search.trim() || undefined, kind, limit });
  return { clients: r.clients, total: r.total ?? r.clients.length, counts: r.counts };
}

export const clientActions = {
  add: (phone: string, reason?: string) => post("/whitelist", { phone, reason }),
  remove: (phone: string) => del(`/whitelist/${enc(phone)}`),
};

// ===== Тестовые bypass-номера (вкладка «Тест») =====
export async function fetchTestNumbers(): Promise<TestNumber[]> {
  return (await apiFetch<{ numbers: TestNumber[] }>("/test-numbers")).numbers;
}

export const testNumberActions = {
  add: (phone: string, label?: string) =>
    apiSend<{ numbers: TestNumber[] }>("/test-numbers", "POST", { phone, label }),
  remove: (phone: string) =>
    apiSend<{ numbers: TestNumber[] }>(`/test-numbers/${enc(phone)}`, "DELETE"),
  reset: (phone: string) =>
    apiSend<{ ok: boolean; phone: string; hadHistory: boolean }>(
      `/test-numbers/${enc(phone)}/reset`, "POST"),
};

// ===== Статистика =====
export async function fetchStats(): Promise<Stats> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 200));
    return mockStats();
  }
  return apiFetch<Stats>("/stats");
}

// ===== Настройки ивента =====
export async function fetchEvent(): Promise<EventSettings> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 150));
    return mockGetEvent();
  }
  return apiFetch<EventSettings>("/event");
}

export async function saveEvent(s: EventSettings): Promise<EventSettings> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 300));
    return mockSetEvent(s);
  }
  return apiSend<EventSettings>("/event", "PUT", s);
}

// ===== Глобальная пауза бота (тех. режим) =====
export async function fetchBotPaused(): Promise<boolean> {
  if (USE_MOCKS) return false;
  const m = await apiFetch<{ botPaused: boolean }>("/meta");
  return !!m.botPaused;
}

export async function setBotPause(paused: boolean): Promise<{ botPaused: boolean }> {
  if (USE_MOCKS) return { botPaused: paused };
  return apiSend<{ botPaused: boolean }>("/bot/pause", "POST", { paused });
}

// ===== Авто-рассылки планировщика (догоны, напоминания) =====
export async function fetchSchedulerEnabled(): Promise<boolean> {
  if (USE_MOCKS) return false;
  const m = await apiFetch<{ schedulerEnabled?: boolean }>("/meta");
  return !!m.schedulerEnabled;
}

export async function setSchedulerEnabled(enabled: boolean): Promise<{ schedulerEnabled: boolean }> {
  if (USE_MOCKS) return { schedulerEnabled: enabled };
  return apiSend<{ schedulerEnabled: boolean }>("/scheduler", "POST", { enabled });
}

// ===== Расписание звонков (Аня/Мила/Рита) =====
export async function fetchAssignees(): Promise<AssigneesResponse> {
  if (USE_MOCKS) {
    return { assignees: [
      { slug: "anya", name: "Аня", color: "#2f7d6d", tz: "America/Mexico_City", start: "10:00", end: "19:00" },
      { slug: "rita", name: "Рита", color: "#b06a3b", tz: "America/Mexico_City", start: "11:00", end: "20:00" },
    ] };
  }
  return apiFetch<AssigneesResponse>("/assignees");
}

export async function saveAssignees(r: AssigneesResponse): Promise<AssigneesResponse> {
  if (USE_MOCKS) return r;
  return apiSend<AssigneesResponse>("/assignees", "PUT", r);
}

// ===== Напоминание дня ивента =====
export async function fetchDayOfPreview(): Promise<DayOfPreview> {
  return apiFetch<DayOfPreview>("/event/day-of/preview");
}

export async function fetchDayOfRecipients(): Promise<DayOfRecipientsResponse> {
  return apiFetch<DayOfRecipientsResponse>("/event/day-of/recipients");
}

export async function sendDayOf(
  recipients: { phone: string; template: string }[], force: boolean,
): Promise<DayOfSendResult> {
  return apiSend<DayOfSendResult>("/event/day-of/send", "POST", { recipients, force });
}

// Файл → base64 (без префикса data:...;base64,).
function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => {
      const s = String(r.result);
      resolve(s.slice(s.indexOf(",") + 1));
    };
    r.onerror = () => reject(new Error(tr("api.readFileFailed")));
    r.readAsDataURL(file);
  });
}

// Загрузить файл картинки-приглашения → Storage → вернуть public URL.
// ===== Медиа с ивентов (галерея фото/видео, бот шлёт лиду) =====
export async function fetchEventMedia(): Promise<EventMediaItem[]> {
  if (USE_MOCKS) return [];
  return (await apiFetch<{ media: EventMediaItem[] }>("/event/media")).media;
}

// Загрузка multipart (видео сжимается на сервере; при отказе — 422 с текстом от бэка).
export async function uploadEventMedia(file: File): Promise<EventMediaItem> {
  const url = new URL(BASE + "/event/media", window.location.origin);
  const form = new FormData();
  form.append("file", file);
  const headers: Record<string, string> = {};
  Object.assign(headers, authHeaders());
  const res = await fetch(url.toString(), { method: "POST", headers, body: form });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json())?.detail ?? detail; } catch { /* not json */ }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<EventMediaItem>;
}

// ===== Свои фоллоу апы (вкладка «Фоллоу апы», 2026-12-02) =====
export async function fetchFollowups(): Promise<{ rules: FollowupRule[]; autoOn: boolean; system: FollowupSystemText[] }> {
  if (USE_MOCKS) return { rules: [], autoOn: true, system: [
    { key: "fu_sin_datos", text: "Hola [имя]! 🤍 ¿sigues soltero y buscando algo serio?", default: "", edited: false, need: [] },
    { key: "ev_dia", text: "Hola! Hoy es nuestro evento y empieza a las [event_time] 🤍\n\nSi quieres alcanzar lugar, aquí lo reservas: [event_link]", default: "", edited: true, need: ["[event_link]"] },
    { key: "llamada_manana", text: "buenos dias! tenemos una llamada hoy a las [hora]", default: "", edited: false, need: ["[hora]"] },
  ] };
  return apiFetch("/followups");
}
export const followupActions = {
  create: (r: FollowupInput) => apiSend<FollowupRule>("/followups", "POST", r),
  patch: (id: string, r: Partial<FollowupInput>) => apiSend<FollowupRule>(`/followups/${enc(id)}`, "PATCH", r),
  remove: (id: string) => apiSend("/followups/" + enc(id), "DELETE"),
  count: (id: string) => apiFetch<{ count: number }>(`/followups/${enc(id)}/count`),
  test: (id: string) => apiSend(`/followups/${enc(id)}/test`, "POST"),
  // системный текст: пусто — вернуть как было
  saveSystem: (key: string, text: string) => apiSend<FollowupSystemText>(`/followups/system/${enc(key)}`, "PUT", { text }),
};
export async function uploadFollowupMedia(file: File): Promise<{ url: string; kind: string }> {
  const url = new URL(BASE + "/followups/media", window.location.origin);
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(url.toString(), { method: "POST", headers: authHeaders(), body: form });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json())?.detail ?? detail; } catch { /* not json */ }
    throw new ApiError(res.status, detail);
  }
  return res.json();
}

export async function deleteEventMedia(id: number): Promise<void> {
  await apiSend(`/event/media/${id}`, "DELETE");
}

export async function uploadInvitation(file: File): Promise<string> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 400));
    return URL.createObjectURL(file); // локальное превью для оффлайн-дев
  }
  const contentBase64 = await fileToBase64(file);
  const res = await apiSend<{ url: string }>("/event/invitation", "POST", {
    contentBase64, contentType: file.type,
  });
  return res.url;
}

// ===== Экспорт лидов в CSV =====
function triggerDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

// «Скачать в Excel» (2026-11-27): файл собирает сервер; имя — из Content-Disposition.
export async function downloadExport(path: string, params: Record<string, unknown>, fallback: string): Promise<void> {
  if (USE_MOCKS) { triggerDownload(new Blob(["mock"], { type: "text/plain" }), fallback); return; }
  const url = new URL(BASE + path, window.location.origin);
  for (const [k, v] of Object.entries(params)) {
    if (v == null || v === "") continue;
    if (Array.isArray(v)) v.forEach((i) => url.searchParams.append(k, String(i)));
    else url.searchParams.set(k, String(v));
  }
  const res = await fetch(url.toString(), { headers: authHeaders(), credentials: "same-origin" });
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || fallback;
  triggerDownload(await res.blob(), name);
}

export const downloads = {
  leads: (q: LeadsQuery) => downloadExport("/leads/export", {
    stage: q.stage, mode: q.mode, search: q.search, sort: q.sort, view: q.view, owner: q.owner, format: "xlsx",
    archive: q.archive ? 1 : undefined,
    source: q.filters?.source, city: q.filters?.city, ageMin: q.filters?.ageMin, ageMax: q.filters?.ageMax,
    callSoon: q.filters?.callSoon ? 1 : undefined, taskOverdue: q.filters?.taskOverdue ? 1 : undefined,
  }, "matchmatch-leads.xlsx"),
  guests: () => downloadExport("/event/guests/export", {}, "guests.xlsx"),
  pastCalls: () => downloadExport("/calls/past/export", {}, "calls.xlsx"),
  clients: (kind?: "clients" | "contacts") => downloadExport("/whitelist/export", { kind }, "clients.xlsx"),
  report: (month: string) => downloadExport("/reports/export", { month }, `report-${month}.xlsx`),
  deals: (product?: DealProduct) => downloadExport("/deals/export", { product }, "deals.xlsx"),
};

// Скачать CSV текущей отфильтрованной выборки (те же фильтры, что на экране «Лиды»).
// Файл собирает бэкенд (весь набор, не только страница). В USE_MOCKS — из моков.
export async function downloadLeadsExport(q: LeadsQuery): Promise<void> {
  if (USE_MOCKS) {
    triggerDownload(new Blob(["﻿" + mockLeadsCsv(q)], { type: "text/csv;charset=utf-8" }),
      "matchmatch-leads.csv");
    return;
  }
  const url = new URL(BASE + "/leads/export", window.location.origin);
  const params: Record<string, unknown> = { stage: q.stage, mode: q.mode, search: q.search, sort: q.sort, view: q.view };
  for (const [k, v] of Object.entries(params)) {
    if (v == null) continue;
    if (Array.isArray(v)) v.forEach((i) => url.searchParams.append(k, String(i)));
    else url.searchParams.set(k, String(v));
  }
  const headers: Record<string, string> = {};
  Object.assign(headers, authHeaders());

  const res = await fetch(url.toString(), { headers });
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  triggerDownload(await res.blob(), "matchmatch-leads.csv");
}

// Тест переписки: прогнать сообщение через реальный пайплайн бота (read-only, без записи).
export async function sendTestChat(body: TestChatRequest): Promise<TestChatResponse> {
  return apiSend<TestChatResponse>("/test-chat", "POST", body);
}

// Кто вошёл (в браузере 401 → экран входа). viaPassword — вошла по паролю (есть «Выйти»).
export interface Me {
  id: number;
  firstName: string | null;
  username: string | null;
  isDev: boolean;
  viaPassword: boolean;
}
export async function fetchMe(): Promise<Me> {
  if (USE_MOCKS) return { id: 0, firstName: "Dev", username: "dev", isDev: true, viaPassword: false };
  return apiFetch<Me>("/me");
}

export async function fetchCalls(): Promise<CallsResponse> {
  if (USE_MOCKS) {
    const t = (d: number, h: number) => { const x = new Date(); x.setDate(x.getDate() + d); x.setHours(h, 0, 0, 0); return x.toISOString(); };
    const soon = (h: number) => { const x = new Date(); x.setHours(Math.min(x.getHours() + h, 23), 30, 0, 0); return x.toISOString(); };
    return {
      awaitingOutcome: [
        { phone: "wa_5215512345678", name: "Carlos Mendoza", age: 42, profession: "Abogado", city: "CDMX", funnelStage: "videocall_set", funnelStageLabel: "Созвон назначен", at: t(0, 10), assignee: "Аня", hasPhoto: true, callId: 1, recordingStatus: "done" },
      ],
      upcoming: [
        // сегодня позже: в демо видно «Созвоны сегодня» и ответ на утреннее напоминание
        { phone: "wa_5218187654321", name: "Miguel Ángel Torres", age: 47, profession: "Empresario", city: "Monterrey", funnelStage: "videocall_set", funnelStageLabel: "Созвон назначен", at: soon(2), assignee: "Рита", hasPhoto: true, confirm: "confirmado" },
        { phone: "wa_521552222222", name: "Héctor Vidal", age: 40, profession: "Médico", city: "CDMX", funnelStage: "videocall_set", funnelStageLabel: "Созвон назначен", at: soon(4), assignee: "Аня", hasPhoto: true, confirm: "pendiente" },
        { phone: "wa_5215500112233", name: "Diego Herrera", age: 38, profession: "Médico cirujano", city: "Puebla", funnelStage: "qualified", funnelStageLabel: "Подходит", at: t(1, 12), assignee: "Аня", hasPhoto: true },
      ],
    };
  }
  return apiFetch<CallsResponse>("/calls");
}

// ===== Созвоны: запись, разбор, итог, подготовка =====

/** Загрузка записи с прогрессом (XHR: у fetch нет прогресса отправки). Ответ 202 — запись принята, разбор идёт. */
export function uploadCallRecording(phone: string, file: File, onProgress: (pct: number) => void,
                                    callAt?: string): Promise<CallRecord> {
  if (USE_MOCKS) {
    return new Promise((res) => {
      let p = 0;
      const t = setInterval(() => { p += 20; onProgress(p); if (p >= 100) { clearInterval(t); res({
        id: 99, phone, callAt: new Date().toISOString(), status: "processing", durationSec: null, summary: null, error: null,
        outcome: null, outcomeReason: null, amount: null, currency: null, createdBy: "Dev", createdAt: new Date().toISOString() }); } }, 200);
    });
  }
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE}/lead/${encodeURIComponent(phone)}/calls/upload`);
    for (const [k, v] of Object.entries(authHeaders())) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100)); };
    xhr.onload = () => {
      let body: any = null;
      try { body = JSON.parse(xhr.responseText); } catch { /* не JSON */ }
      if (xhr.status >= 200 && xhr.status < 300 && body?.call) resolve(body.call as CallRecord);
      else reject(new ApiError(xhr.status, body?.detail || xhr.statusText || tr("api.uploadFailed")));
    };
    xhr.onerror = () => reject(new ApiError(0, tr("api.noConnection")));
    const form = new FormData();
    form.append("file", file);
    if (callAt) form.append("callAt", callAt);
    xhr.send(form);
  });
}

export async function fetchCallItem(id: number): Promise<CallRecord> {
  if (USE_MOCKS) {
    return { id, phone: "wa_5215512345678", callAt: new Date().toISOString(), status: "done", durationSec: 2710,
      summary: null, error: null, outcome: null, outcomeReason: null, amount: null, currency: null, createdBy: "Аня",
      createdAt: new Date().toISOString(),
      transcript: "— Hola Carlos, ¿cómo estás?\n— Muy bien, gracias Anna. Te cuento un poco lo que busco…" };
  }
  return apiFetch<CallRecord>(`/calls/item/${id}`);
}

export async function setCallOutcome(phone: string, body: {
  outcome: CallOutcome; reason?: string; amount?: number; callId?: number | null;
  task?: { title: string; dueAt?: string; assignee?: string | null } | null;   // «что дальше» (шаг 7)
  product?: "agency" | "event";   // что купил / обсуждали — сделка в своей воронке
}): Promise<CallRecord> {
  if (USE_MOCKS) {
    return { id: body.callId ?? 1, phone, callAt: new Date().toISOString(), status: "none", durationSec: null, summary: null,
      error: null, outcome: body.outcome, outcomeReason: body.reason ?? null, amount: body.amount ?? null, currency: null,
      createdBy: "Dev", createdAt: new Date().toISOString() };
  }
  return (await apiSend<{ call: CallRecord }>(`/lead/${encodeURIComponent(phone)}/calls/outcome`, "POST",
    { ...body, callId: body.callId ?? undefined, task: body.task ?? undefined })).call;
}

export async function fetchBrief(phone: string): Promise<string> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 600));
    return "- Карлос, 42, юрист, CDMX, холост\n- Ищет серьёзные отношения, хочет детей\n- Спрашивал, есть ли встречи вживую\n- Цену видел ($10,000), не возражал\n- На созвоне: показать примеры анкет, рассказать про переезд";
  }
  return (await apiSend<{ text: string }>(`/lead/${encodeURIComponent(phone)}/brief`, "POST")).text;
}

export async function setOwner(phone: string, owner: string | null): Promise<void> {
  if (USE_MOCKS) { mockSetOwner(phone, owner); return; }
  await apiSend(`/lead/${encodeURIComponent(phone)}/owner`, "PUT", { owner });
}

// ===== Задачи =====
export async function fetchTasks(view: "today" | "overdue" | "upcoming" | "done", assignee?: string): Promise<TaskItem[]> {
  if (USE_MOCKS) {
    // примеры для демо CRM: просроченная, на сегодня, на потом, сделанная
    const at = (d: number, h = 18) => { const x = new Date(); x.setDate(x.getDate() + d); x.setHours(h, 0, 0, 0); return x.toISOString(); };
    const all: Record<string, TaskItem[]> = {
      overdue: [{ id: 1, phone: "wa_5215512345678", leadName: "Carlos Mendoza", title: "Написать Карлосу про решение",
                  dueAt: at(-1), assignee: "Аня", doneAt: null, createdAt: at(-3) }],
      today: [{ id: 2, phone: "wa_5215599887766", leadName: "Fernando Lozano", title: "Позвонить, он просил звонок",
                dueAt: at(0), assignee: "Рита", doneAt: null, createdAt: at(-1) },
              { id: 3, phone: "wa_5213322110099", leadName: "Ricardo Salinas", title: "Посмотреть его Instagram и решить",
                dueAt: at(0, 20), assignee: "Аня", doneAt: null, createdAt: at(0, 9) }],
      upcoming: [{ id: 4, phone: "wa_5218187654321", leadName: "Miguel Ángel Torres", title: "Прислать договор после созвона",
                   dueAt: at(3), assignee: "Рита", doneAt: null, createdAt: at(0, 9) }],
      done: [{ id: 5, phone: "wa_5215512345678", leadName: "Carlos Mendoza", title: "Отправить 3 примера анкет",
               dueAt: at(-2), assignee: "Аня", doneAt: at(-2, 15), createdAt: at(-4) }],
    };
    return (all[view] ?? []).filter((x) => !assignee || x.assignee === assignee);
  }
  return (await apiFetch<{ tasks: TaskItem[] }>("/tasks", { view, assignee })).tasks;
}
export async function addTask(phone: string, body: { title: string; dueAt?: string; assignee?: string | null }): Promise<TaskItem> {
  if (USE_MOCKS) return { id: Date.now(), phone, leadName: null, title: body.title, dueAt: body.dueAt ?? null,
    assignee: body.assignee ?? null, doneAt: null, createdAt: new Date().toISOString() };
  return (await apiSend<{ task: TaskItem }>(`/lead/${encodeURIComponent(phone)}/tasks`, "POST", body)).task;
}
export async function doneTask(id: number): Promise<void> {
  if (USE_MOCKS) return;
  await apiSend(`/tasks/${id}/done`, "POST");
}

// ===== Воронка и правка лида =====
export async function fetchPipeline(old = false): Promise<PipelineColumn[]> {
  if (USE_MOCKS) {
    const all = mockLeads({ limit: 100 }).leads;
    const col = (key: string, label: string, stage: FunnelStage, codes: FunnelStage[]): PipelineColumn => {
      // как на сервере: лид с открытой сделкой — уже в «Сделках», не на доске лидов
      const open = (phone: string) => mockLeadDeals(phone).some((d) => ["open", "proposal", "contract", "deferred"].includes(d.status));
      const leads = all.filter((l) => codes.includes(l.funnelStage) && !open(l.phone));
      return { key, label, stage, count: leads.length, leads };
    };
    return [
      col("new", "Новые", "qualifying", ["new", "qualifying"]),
      col("photo", "Ждём фото", "photo_pending", ["photo_pending"]),
      col("qualified", "Подходят", "qualified", ["qualified"]),
      col("pitched", "Узнали цену", "pitched", ["pitched"]),
      col("call", "Созвон назначен", "videocall_set", ["videocall_set"]),
      col("rejected", "Не подошли", "rejected", ["rejected"]),
    ];
  }
  return (await apiFetch<{ columns: PipelineColumn[] }>("/pipeline", old ? { old: 1 } : undefined)).columns;
}

export async function setStage(phone: string, stage: FunnelStage, extra?: { reason?: string; amount?: number }): Promise<void> {
  if (USE_MOCKS) return;
  await apiSend(`/lead/${encodeURIComponent(phone)}/stage`, "PUT", { stage, ...extra });
}

export interface LeadFieldsPatch {
  name?: string | null; age?: number | null; profession?: string | null; city?: string | null;
  maritalStatus?: string | null; interest?: string | null; source?: string | null;
}
export async function patchLeadFields(phone: string, patch: LeadFieldsPatch): Promise<void> {
  if (USE_MOCKS) { mockPatchFields(phone, patch as Record<string, unknown>); return; }
  await apiSend(`/lead/${encodeURIComponent(phone)}/fields`, "PUT", patch);
}

export async function fetchReport(month: string): Promise<MonthReport> {
  if (USE_MOCKS) {
    return {
      month, leads: { total: 129, whatsapp: 120, telegram: 9 },
      confirmations: { sent: 14, confirmed: 9, rescheduled: 2, cancelled: 1, text: 1, noAnswer: 1 },
      cohort: { leads: 129, call: 11, won_agency: 2, won_event: 4 },
      funnel: [
        { key: "leads", label: "Новые лиды", value: 129 }, { key: "qualified", label: "Подходят", value: 31 },
        { key: "pitched", label: "Узнали цену", value: 22 }, { key: "call", label: "Созвон назначен", value: 11 },
        { key: "held", label: "Созвон прошёл", value: 8 }, { key: "bought", label: "Купили", value: 3 },
      ],
      calls: { bought: 3, not_bought: 4, thinking: 1, no_show: 2, rescheduled: 1 }, notBought: 6, amount: 30000,
      avgDaysToBuy: 9.5, reasons: [{ reason: "дорого", count: 3 }, { reason: "не сейчас", count: 2 }, { reason: "пропал", count: 1 }],
      byManager: [{ name: "Аня", calls: 6, bought: 2 }, { name: "Рита", calls: 4, bought: 1 }],
      trend: [{ month: "2026-09", leads: 198, bought: 1 }, { month: "2026-10", leads: 246, bought: 2 }, { month: "2026-11", leads: 129, bought: 3 }],
      deals: {
        agency: { won: 2, lost: 3, open: 5, winRate: 40, wonNewLeads: 1, value: [{ currency: "USD", amount: 25000 }],
                  received: [{ currency: "USD", amount: 15000 }], daysToClose: 18.5, callsToClose: 1.5 },
        event: { won: 6, lost: 1, open: 2, winRate: 85.7, wonNewLeads: 4, value: [{ currency: "MXN", amount: 36000 }],
                 received: [{ currency: "MXN", amount: 36000 }], daysToClose: 6, callsToClose: 0.3 },
        lostReasons: [{ reason: "price", count: 2 }, { reason: "timing", count: 1 }, { reason: "no_response", count: 1 }],
      },
    };
  }
  return apiFetch<MonthReport>("/reports", { month });
}

// ===== Новый лид, гости ивента, прошедшие созвоны (2026-11-27) =====
export async function createLead(body: NewLeadInput): Promise<NewLeadResult> {
  if (USE_MOCKS) return { existed: body.phone.replace(/\D/g, "").endsWith("5678"), phone: "wa_5215512345678", name: body.name ?? null };
  return apiSend<NewLeadResult>("/lead", "POST", body);
}

export async function fetchEventGuests(): Promise<EventGuests> {
  if (USE_MOCKS) return mockEventGuests();
  return apiFetch<EventGuests>("/event/guests");
}

export async function setGuestStatus(phone: string, status: GuestStatus | null, note?: string): Promise<void> {
  if (USE_MOCKS) return;
  await apiSend(`/lead/${encodeURIComponent(phone)}/event-guest`, "PUT", { status, note });
}

export async function setEventCapacity(capacity: number | null): Promise<void> {
  if (USE_MOCKS) return;
  await apiSend("/event/capacity", "PUT", { capacity });
}

export async function fetchPastCalls(offset = 0): Promise<{ calls: PastCall[]; hasMore: boolean }> {
  if (USE_MOCKS) return mockPastCalls();
  return apiFetch<{ calls: PastCall[]; hasMore: boolean }>("/calls/past", { offset });
}

// ===== Сделки (план Риты, 2026-11-27) =====
export interface DealPatch {
  status?: DealStatus; amount?: number | null; currency?: string | null; paidAmount?: number | null;
  payment?: number;   // пришло сейчас: новая оплата
  paidAt?: string | null; lostReason?: LostReason | null; owner?: string | null; notes?: string | null; eventDate?: string | null;
}

export async function fetchLeadDeals(phone: string): Promise<Deal[]> {
  if (USE_MOCKS) return mockLeadDeals(phone);
  return (await apiFetch<{ deals: Deal[] }>(`/lead/${encodeURIComponent(phone)}/deals`)).deals;
}

export async function createDeal(phone: string, body: { product: DealProduct; amount?: number; status?: DealStatus; eventDate?: string; owner?: string | null }): Promise<Deal> {
  if (USE_MOCKS) return { ...mockLeadDeals(phone)[0], id: String(Date.now()), product: body.product, status: body.status ?? "open", amount: body.amount ?? null };
  return (await apiSend<{ deal: Deal }>(`/lead/${encodeURIComponent(phone)}/deals`, "POST", body)).deal;
}

export async function patchDeal(id: string, patch: DealPatch): Promise<Deal> {
  if (USE_MOCKS) return mockPatchDeal(id, patch);
  return (await apiSend<{ deal: Deal }>(`/deals/${encodeURIComponent(id)}`, "PATCH", patch)).deal;
}

/** Пришли деньги (часть или всё): своя строка с датой, в отчет попадет в месяц этой даты. paidAt — «ГГГГ-ММ-ДД». */
export async function addDealPayment(id: string, body: { amount: number; paidAt?: string }): Promise<Deal> {
  if (USE_MOCKS) return mockAddPayment(id, body.amount, body.paidAt);
  return (await apiSend<{ deal: Deal }>(`/deals/${encodeURIComponent(id)}/payments`, "POST", body)).deal;
}

export async function deleteDealPayment(id: string, paymentId: number): Promise<Deal> {
  if (USE_MOCKS) return mockDeletePayment(id, paymentId);
  return (await apiSend<{ deal: Deal }>(`/deals/${encodeURIComponent(id)}/payments/${paymentId}`, "DELETE")).deal;
}

export async function deleteDeal(id: string): Promise<void> {
  if (USE_MOCKS) return;
  await apiSend(`/deals/${encodeURIComponent(id)}`, "DELETE");
}

export async function fetchDealsBoard(product: DealProduct): Promise<DealsBoard> {
  if (USE_MOCKS) return mockDealsBoard(product);
  return apiFetch<DealsBoard>("/deals", { product });
}

// ===== Ссылки на бота с меткой источника (2026-11-28) =====
export async function fetchLinks(): Promise<LeadLinks> {
  if (USE_MOCKS) return mockLinks();
  return apiFetch<LeadLinks>("/links");
}
export async function addLink(body: { label: string; where?: string; who?: string }): Promise<LeadLinks> {
  if (USE_MOCKS) return mockLinkAdd(body);
  return apiSend<LeadLinks>("/links", "POST", body);
}
export async function patchLink(code: string, body: { label?: string; where?: string; who?: string }): Promise<LeadLinks> {
  if (USE_MOCKS) return mockLinkPatch(code, body);
  return apiSend<LeadLinks>(`/links/${encodeURIComponent(code)}`, "PATCH", body);
}
export async function deleteLink(code: string): Promise<LeadLinks> {
  if (USE_MOCKS) return mockLinkDelete(code);
  return apiSend<LeadLinks>(`/links/${encodeURIComponent(code)}`, "DELETE");
}

// ===== Дубли (2026-11-28) =====
export async function fetchDuplicates(phone: string): Promise<LeadDuplicate[]> {
  if (USE_MOCKS) return phone === "wa_5215500112233" ? [{ phone: "tg_900111", name: "Diego H.", age: 38, stage: "new", stageLabel: "Новый",
    channel: "telegram", lastInboundAt: new Date().toISOString(), reasons: ["phone"], reasonText: "тот же номер" }] : [];
  return (await apiFetch<{ duplicates: LeadDuplicate[] }>(`/lead/${encodeURIComponent(phone)}/duplicates`)).duplicates;
}
/** Объединить карточки. Остается Telegram-карточка — ее ключ и возвращаем (может быть не та, что открыта). */
export async function mergeLead(phone: string, other: string): Promise<string> {
  if (USE_MOCKS) return phone;
  return (await apiSend<{ main: string }>(`/lead/${encodeURIComponent(phone)}/merge`, "POST", { other })).main;
}
