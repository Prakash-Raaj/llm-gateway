import { describe, expect, it } from "vitest";
import { changes, DEFAULT_FORM, formFromKey, parseKeyForm, visibleKeys } from "./keyForm";
import type { KeyInfo } from "./types";

const key = (id: number, extra: Partial<KeyInfo> = {}): KeyInfo => ({
  id, name: `k${id}`, key_prefix: "gw_abc", rpm_limit: 60, tpm_limit: 100000, semantic_threshold: null,
  created_at: "2026-12-20T10:00:00Z", revoked_at: null, ...extra,
});

describe("parseKeyForm", () => {
  it("turns form strings into an API body; empty threshold = default", () => {
    expect(parseKeyForm({ ...DEFAULT_FORM, name: "  svc  " })).toEqual({
      ok: true, key: { name: "svc", rpm_limit: 60, tpm_limit: 100000, semantic_threshold: null },
    });
    const parsed = parseKeyForm({ ...DEFAULT_FORM, name: "svc", threshold: "0.86" });
    expect(parsed.ok && parsed.key.semantic_threshold).toBe(0.86);
  });

  it.each([
    [{ name: " " }, "Name"],
    [{ rpm: "0" }, "RPM"],
    [{ rpm: "1.5" }, "RPM"],
    [{ tpm: "abc" }, "TPM"],
    [{ threshold: "0" }, "threshold"],
    [{ threshold: "1.2" }, "threshold"],
  ])("rejects %o", (bad, field) => {
    const parsed = parseKeyForm({ ...DEFAULT_FORM, name: "svc", ...bad });
    expect(parsed.ok).toBe(false);
    expect(!parsed.ok && parsed.error).toContain(field);
  });
});

describe("changes", () => {
  it("sends only what changed", () => {
    const original = key(1, { semantic_threshold: 0.95 });
    expect(changes(original, { name: "k1", rpm_limit: 60, tpm_limit: 5000, semantic_threshold: 0.95 }))
      .toEqual({ tpm_limit: 5000 });
  });

  it("sends null to reset the threshold to the default", () => {
    const original = key(1, { semantic_threshold: 0.95 });
    const parsed = parseKeyForm({ ...formFromKey(original), threshold: "" });
    expect(parsed.ok && changes(original, parsed.key)).toEqual({ semantic_threshold: null });
  });

  it("round-trips an unchanged key to an empty update", () => {
    const original = key(1, { semantic_threshold: 0.9, rpm_limit: 5 });
    const parsed = parseKeyForm(formFromKey(original));
    expect(parsed.ok && changes(original, parsed.key)).toEqual({});
  });
});

describe("visibleKeys", () => {
  const keys = [key(1), key(2, { revoked_at: "2026-12-20T11:00:00Z" }), key(3)];

  it("hides revoked keys and puts the newest first", () => {
    expect(visibleKeys(keys, false).map((k) => k.id)).toEqual([3, 1]);
  });

  it("lists revoked keys after active ones when asked", () => {
    expect(visibleKeys(keys, true).map((k) => k.id)).toEqual([3, 1, 2]);
  });
});
