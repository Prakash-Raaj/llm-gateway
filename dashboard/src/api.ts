import type { CreatedKey, KeyInfo, KeyUpdate, NewKey } from "./types";

// Admin key lives in sessionStorage: survives reloads, cleared when the tab closes
const STORAGE_KEY = "gateway-admin-key";

export const getKey = () => sessionStorage.getItem(STORAGE_KEY);
export const setKey = (key: string) => sessionStorage.setItem(STORAGE_KEY, key);
export const clearKey = () => sessionStorage.removeItem(STORAGE_KEY);

// Thrown when the gateway rejects the key; the app goes back to the login page
export class Unauthorized extends Error {}

// Call a gateway path with the stored admin key; JSON in and out, a 401 logs out
export async function api<T>(path: string, { method = "GET", body }: { method?: string; body?: unknown } = {}): Promise<T> {
  const headers: Record<string, string> = { Authorization: `Bearer ${getKey() ?? ""}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (res.status === 401) {
    clearKey();
    throw new Unauthorized("Admin key rejected");
  }
  if (!res.ok) throw new Error((await errorDetail(res)) ?? `${path} failed: ${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

// FastAPI errors: {"detail": "text"} or, for validation, {"detail": [{"loc": [...], "msg": "..."}]}
async function errorDetail(res: Response): Promise<string | null> {
  try {
    const { detail } = await res.json();
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((d) => `${d.loc?.at(-1) ?? "request"}: ${d.msg}`).join("; ");
  } catch {
    // not JSON: fall back to the status line
  }
  return null;
}

// Key management (app/admin.py)
export const listKeys = () => api<KeyInfo[]>("/admin/keys");
export const createKey = (body: NewKey) => api<CreatedKey>("/admin/keys", { method: "POST", body });
export const updateKey = (id: number, body: KeyUpdate) => api<KeyInfo>(`/admin/keys/${id}`, { method: "PATCH", body });
export const revokeKey = (id: number) => api<KeyInfo>(`/admin/keys/${id}`, { method: "DELETE" });

// Login check: true if the gateway accepts this key as the admin key
export async function checkKey(key: string): Promise<boolean> {
  const res = await fetch("/admin/me", { headers: { Authorization: `Bearer ${key}` } });
  if (res.status === 401) return false;
  if (!res.ok) throw new Error(`Gateway error: ${res.status}`);
  return true;
}