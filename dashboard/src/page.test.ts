import { describe, expect, it } from "vitest";
import { pageFromHash } from "./page";

describe("pageFromHash", () => {
  it("maps the hash to a page, defaulting to stats", () => {
    expect(pageFromHash("#/keys")).toBe("keys");
    expect(["", "#/", "#/nope"].map(pageFromHash)).toEqual(["stats", "stats", "stats"]);
  });
});
