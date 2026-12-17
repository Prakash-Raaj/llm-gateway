import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, checkKey, getKey, setKey, Unauthorized } from "./api";
import { pct, severity, usd } from "./format";

// Fake fetch that records the request and answers with `status`
function mockFetch(status: number, body: unknown = {}) {
  const fn = vi.fn(async (_url: string, _init?: RequestInit) =>
    new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fn);
  return fn;
}

beforeEach(() => sessionStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("api", () => {
  it("sends the stored admin key as a Bearer token", async () => {
    setKey("secret");
    const fetch = mockFetch(200, { ok: 1 });
    expect(await api("/admin/stats/cost")).toEqual({ ok: 1 });
    expect(fetch.mock.calls[0][1]?.headers).toEqual({ Authorization: "Bearer secret" });
  });

  it("logs out on 401", async () => {
    setKey("stale");
    mockFetch(401);
    await expect(api("/admin/stats/cost")).rejects.toBeInstanceOf(Unauthorized);
    expect(getKey()).toBeNull();
  });

  it("keeps the key on other errors", async () => {
    setKey("secret");
    mockFetch(500);
    await expect(api("/admin/stats/cost")).rejects.toThrow("500");
    expect(getKey()).toBe("secret");
  });
});

describe("checkKey", () => {
  it("accepts a key the gateway accepts", async () => {
    const fetch = mockFetch(200);
    expect(await checkKey("good")).toBe(true);
    expect(fetch.mock.calls[0][0]).toBe("/admin/me");
  });

  it("rejects a key the gateway rejects", async () => {
    mockFetch(401);
    expect(await checkKey("bad")).toBe(false);
  });
});

describe("format", () => {
  it("shows missing rates as a dash, not 0%", () => {
    expect(pct(null)).toBe("—");
    expect(pct(0)).toBe("0.0%");
    expect(pct(0.8197)).toBe("82.0%");
  });

  it("keeps tiny costs readable", () => {
    expect(usd(0)).toBe("$0");
    expect(usd(0.001626)).toBe("$0.001626");
    expect(usd(1.75)).toBe("$1.7500");
  });

  it("grades failure rates", () => {
    expect([severity(null), severity(0.01), severity(0.05), severity(0.45)]).toEqual(["ok", "ok", "elevated", "high"]);
  });
});
