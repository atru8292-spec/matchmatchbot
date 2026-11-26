// Вход в CRM с компьютера по паролю (crm_auth.py, 2026-11-26). Внутри Telegram не нужен — там initData.
import { ApiError, authHeaders } from "./api";
import { tr } from "./i18n";

const BASE = (import.meta as any).env?.VITE_API_BASE ?? "/api/mini";

export interface CrmUser {
  login: string;
  name: string;
}

async function post<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(BASE + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: body != null ? JSON.stringify(body) : undefined,
    credentials: "same-origin",
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json())?.detail ?? detail; } catch { /* не JSON */ }
    // 401 входа — «неверный пароль», а не «сессия кончилась»: без события выхода
    throw Object.assign(new Error(typeof detail === "string" ? detail : tr("api.error")), { status: res.status });
  }
  return res.json() as Promise<T>;
}

export async function fetchCrmUsers(): Promise<CrmUser[]> {
  const res = await fetch(BASE + "/auth/users");
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return (await res.json()).users as CrmUser[];
}

export function login(loginName: string, password: string) {
  return post<{ ok: true; login: string; name: string }>("/auth/login", { login: loginName, password });
}

export function setPasswordByInvite(loginName: string, token: string, password: string) {
  return post<{ ok: true; login: string; name: string }>("/auth/set-password", { login: loginName, token, password });
}

export function changePassword(oldPassword: string, newPassword: string) {
  return post<{ ok: true }>("/auth/change-password", { old: oldPassword, new: newPassword });
}

export function logout() {
  return post<{ ok: true }>("/auth/logout");
}

export interface Invite {
  token: string;
  login: string;
}

// Разовая ссылка: …/app/#invite=<токен>&u=<логин> (фрагмент не уходит на сервер и в логи)
export function readInvite(): Invite | null {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const token = params.get("invite");
  const loginName = params.get("u");
  return token && loginName ? { token, login: loginName } : null;
}

export function clearInvite(): void {
  history.replaceState(null, "", window.location.pathname + window.location.search);
}

export const MIN_PASSWORD = 8;
