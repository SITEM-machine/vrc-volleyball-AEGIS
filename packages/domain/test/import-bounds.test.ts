import { describe, expect, it } from "vitest";
import {
  defaultImportBounds,
  matchFolderFrameRange,
  validateImportBounds,
  validateSeparateImportBounds,
} from "../src/import-bounds.js";

describe("import bounds", () => {
  it("defaults to full source", () => {
    expect(defaultImportBounds(899)).toEqual({
      startFrame: 0,
      endFrame: 899,
    });
  });

  it("rejects end before start", () => {
    expect(validateImportBounds(10, 5, 100)).toBe(false);
  });

  it("maps source range to folder frame 0 base", () => {
    expect(matchFolderFrameRange(100, 500)).toEqual({
      startFrame: 0,
      endFrame: 400,
    });
  });

  it("separate mode requires both streams to contain bounds", () => {
    expect(validateSeparateImportBounds(0, 800, 999, 899)).toBe(true);
    expect(validateSeparateImportBounds(0, 900, 999, 899)).toBe(false);
  });
});
