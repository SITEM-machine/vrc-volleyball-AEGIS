import { describe, expect, it } from "vitest";
import { planImportMatch } from "../src/import-match.js";

describe("planImportMatch", () => {
  it("creates record with waiting positioning", () => {
    const plan = planImportMatch({
      overheadFilename: "20261005_2100_game.mp4",
      sideFilename: "side.mp4",
      resolution: "fhd",
      fps: 30,
      startFrame: 0,
      endFrame: 900,
      importedAtMs: 100,
      existingFolderNames: [],
    });
    expect(plan.ok).toBe(true);
    if (!plan.ok) return;
    expect(plan.record.analysis.positioning).toBe("waiting");
    expect(plan.record.matchDateTime?.hour).toBe(21);
  });

  it("rejects invalid extension", () => {
    const plan = planImportMatch({
      overheadFilename: "a.mov",
      sideFilename: "b.mp4",
      resolution: "fhd",
      fps: 30,
      startFrame: 0,
      endFrame: 1,
      importedAtMs: 1,
      existingFolderNames: [],
    });
    expect(plan.ok).toBe(false);
  });
});
