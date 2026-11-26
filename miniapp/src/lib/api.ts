// HTTP-клиент мини-CRM. Добавляет заголовок Authorization: tma <initData>
// (если открыто внутри Telegram) и разбирает ответы /api/mini/*.
//
// Пока USE_MOCKS=true (Фаза 0) реальные запросы к бэкенду не идут — данные из mock.ts.
// При соединении с API просто выключим USE_MOCKS и включим fetchLeadsApi.
import { initTelegram } from "./telegram";
import {
  mockClients, mockGetEvent, mockLeadDetail, mockLeads, mockLeadsCsv, mockSetEvent, mockStats, USE_MOCKS,
} from "./mock";
import type {
  AssigneesResponse, CallItem, DayOfPreview, DayOfRecipientsResponse, DayOfSendResult,
  EventMediaItem, EventSettings, LeadDetail, LeadsPage, LeadsQuery, Stats,
  TestChatRequest, TestChatResponse, TestNumber, TimelineItem, WhitelistClient,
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
async function apiSend<T>(path: string, method: "POST" | "PUT" | "DELETE", body?: unknown): Promise<T> {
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
    limit: q.limit, offset: q.offset, view: q.view,
  });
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

export const leadActions = {
  takeover: (phone: string) => post(`/lead/${enc(phone)}/takeover`),
  release: (phone: string) => post(`/lead/${enc(phone)}/release`),
  stop: (phone: string) => post(`/lead/${enc(phone)}/stop`),
  resume: (phone: string) => post(`/lead/${enc(phone)}/resume`),
  addNote: (phone: string, text: string) => post(`/lead/${enc(phone)}/notes`, { text }),
  addWhitelist: (phone: string, reason?: string) => post(`/lead/${enc(phone)}/whitelist`, { reason }),
  removeWhitelist: (phone: string) => del(`/lead/${enc(phone)}/whitelist`),
};

function post(path: string, body?: unknown) {
  if (USE_MOCKS) return Promise.resolve({ ok: true });
  return apiSend(path, "POST", body);
}
function del(path: string) {
  if (USE_MOCKS) return Promise.resolve({ ok: true });
  return apiSend(path, "DELETE");
}

// ===== Экран «Клиенты» (whitelist) =====
// Поиск на сервере: клиентов тысячи, а номер может лежать как wa_52… или wa_521…
// (бэкенд ищет по последним 10 цифрам). total — сколько всего под поиском.
export interface ClientsPage { clients: WhitelistClient[]; total: number }

export async function fetchClients(search = ""): Promise<ClientsPage> {
  if (USE_MOCKS) {
    await new Promise((r) => setTimeout(r, 200));
    const all = mockClients();
    return { clients: all, total: all.length };
  }
  const r = await apiFetch<{ clients: WhitelistClient[]; total?: number }>(
    "/whitelist", { search: search.trim() || undefined });
  return { clients: r.clients, total: r.total ?? r.clients.length };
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
  return apiFetch<AssigneesResponse>("/assignees");
}

export async function saveAssignees(r: AssigneesResponse): Promise<AssigneesResponse> {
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
    r.onerror = () => reject(new Error("Не удалось прочитать файл"));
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

export async function fetchCalls(): Promise<CallItem[]> {
  if (USE_MOCKS) {
    const t = (d: number, h: number) => { const x = new Date(); x.setDate(x.getDate() + d); x.setHours(h, 0, 0, 0); return x.toISOString(); };
    return [
      { phone: "wa_5215512345678", name: "Carlos Mendoza", age: 42, profession: "Abogado", city: "CDMX", funnelStage: "videocall_set", funnelStageLabel: "Записан на звонок", at: t(0, 17), assignee: "Аня", hasPhoto: true },
      { phone: "wa_5218187654321", name: "Miguel Ángel Torres", age: 38, profession: "Arquitecto", city: "Monterrey", funnelStage: "videocall_set", funnelStageLabel: "Записан на звонок", at: t(1, 10), assignee: "Рита", hasPhoto: false },
      { phone: "wa_5213322110099", name: "Ricardo Salinas", age: 51, profession: "Empresario", city: "Guadalajara", funnelStage: "videocall_set", funnelStageLabel: "Записан на звонок", at: t(3, 12), assignee: "Аня", hasPhoto: true },
    ];
  }
  return (await apiFetch<{ calls: CallItem[] }>("/calls")).calls;
}
