// Admin key lives in sessionStorage: survives reloads, cleared when the tab closes
const STORAGE_KEY = "gateway-admin-key";

export const getKey = () => sessionStorage.getItem(STORAGE_KEY);
export const setKey = (key: string) => sessionStorage.setItem(STORAGE_KEY, key);
export const clearKey = () => sessionStorage.removeItem(STORAGE_KEY);

// Thrown when the gateway rejects the key; the app goes back to the login page
export class Unauthorized extends Error {}

// GET a gateway path with the stored admin key; a 401 logs out
export async function api<T>(path: string): Promise<T> {
  const res = await fetch(path, { headers: { Authorization: `Bearer ${getKey() ?? ""}` } });
  if (res.status === 401) {
    clearKey();
    throw new Unauthorized("Admin key rejected");
  }
  if (!res.ok) throw new Error(`${path} failed: ${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

// Login check: true if the gateway accepts this key as the admin key
export async function checkKey(key: string): Promise<boolean> {
  const res = await fetch("/admin/me", { headers: { Authorization: `Bearer ${key}` } });
  if (res.status === 401) return false;
  if (!res.ok) throw new Error(`Gateway error: ${res.status}`);
  return true;
}
