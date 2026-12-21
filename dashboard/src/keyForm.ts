import type { KeyInfo, KeyUpdate, NewKey } from "./types";

// Raw form fields: inputs give strings; an empty threshold means "use the gateway default"
export interface KeyFormValues {
  name: string;
  rpm: string;
  tpm: string;
  threshold: string;
}

export const DEFAULT_FORM: KeyFormValues = { name: "", rpm: "60", tpm: "100000", threshold: "" };

export const formFromKey = (k: KeyInfo): KeyFormValues => ({
  name: k.name,
  rpm: String(k.rpm_limit),
  tpm: String(k.tpm_limit),
  threshold: k.semantic_threshold === null ? "" : String(k.semantic_threshold),
});

type Parsed = { ok: true; key: Required<NewKey> } | { ok: false; error: string };

// Same rules as the API (app/admin.py), checked early for a friendlier message; the server still decides
export function parseKeyForm(v: KeyFormValues): Parsed {
  const name = v.name.trim();
  if (!name) return { ok: false, error: "Name is required" };
  const rpm = Number(v.rpm);
  const tpm = Number(v.tpm);
  if (!Number.isInteger(rpm) || rpm <= 0) return { ok: false, error: "RPM limit must be a whole number above 0" };
  if (!Number.isInteger(tpm) || tpm <= 0) return { ok: false, error: "TPM limit must be a whole number above 0" };
  let threshold: number | null = null;
  if (v.threshold.trim() !== "") {
    threshold = Number(v.threshold);
    if (!(threshold > 0 && threshold <= 1)) return { ok: false, error: "Semantic threshold must be above 0 and at most 1" };
  }
  return { ok: true, key: { name, rpm_limit: rpm, tpm_limit: tpm, semantic_threshold: threshold } };
}

// PATCH body: only the fields that changed (null threshold = reset to default)
export function changes(original: KeyInfo, next: Required<NewKey>): KeyUpdate {
  const out: KeyUpdate = {};
  if (next.rpm_limit !== original.rpm_limit) out.rpm_limit = next.rpm_limit;
  if (next.tpm_limit !== original.tpm_limit) out.tpm_limit = next.tpm_limit;
  if (next.semantic_threshold !== original.semantic_threshold) out.semantic_threshold = next.semantic_threshold;
  return out;
}

// Active keys first (newest on top), then revoked ones if asked for
export function visibleKeys(keys: KeyInfo[], showRevoked: boolean): KeyInfo[] {
  const newestFirst = [...keys].sort((a, b) => b.id - a.id);
  const active = newestFirst.filter((k) => !k.revoked_at);
  return showRevoked ? [...active, ...newestFirst.filter((k) => k.revoked_at)] : active;
}
