import { describe, expect, it } from "vitest";
import {
  formatMissingMatchFilesJa,
  missingRequiredMatchFiles,
} from "../src/match-folder.js";

describe("formatMissingMatchFilesJa", () => {
  it("lists missing files in Japanese", () => {
    const missing = missingRequiredMatchFiles({
      hasMarker: true,
      hasOverheadVideo: false,
      hasSideVideo: false,
    });
    expect(formatMissingMatchFilesJa(missing)).toBe(
      "overhead.mp4（見下ろし）、side.mp4（横）",
    );
  });
});
