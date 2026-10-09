import { describe, expect, it } from "vitest";
import {
  clearPreferencesOnUninstallKeepMatches,
  DEFAULT_APP_SETTINGS,
  recordMatchOpened,
} from "../src/app-settings.js";

describe("app settings", () => {
  it("updates last opened on open", () => {
    const next = recordMatchOpened(DEFAULT_APP_SETTINGS, "m1", 100);
    expect(next.lastOpenedByMatchId.m1).toBe(100);
  });

  it("clears preferences on uninstall keep matches", () => {
    const s = recordMatchOpened(DEFAULT_APP_SETTINGS, "m1", 100);
    expect(clearPreferencesOnUninstallKeepMatches()).toEqual(
      DEFAULT_APP_SETTINGS,
    );
    expect(s.lastOpenedByMatchId.m1).toBe(100);
  });
});
