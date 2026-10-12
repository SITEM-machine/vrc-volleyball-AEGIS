import { describe, expect, it } from "vitest";
import { validateImportDisplayNames } from "../src/import-display-names.js";

describe("validateImportDisplayNames", () => {
  it("allows all empty", () => {
    expect(
      validateImportDisplayNames(
        ["", "", "", ""],
        ["", "", "", ""],
      ).ok,
    ).toBe(true);
  });

  it("rejects duplicate across sides", () => {
    expect(
      validateImportDisplayNames(
        ["alpha", "", "", ""],
        ["alpha", "", "", ""],
      ),
    ).toEqual({ ok: false, reason: "duplicate-display-name" });
  });
});
