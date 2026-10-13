import { describe, expect, it } from "vitest";
import { planImportMatch } from "../src/import-match.js";

const emptyNames = {
  left: ["", "", "", ""],
  right: ["", "", "", ""],
};

describe("planImportMatch", () => {
  it("creates record with waiting positioning (separate)", () => {
    const plan = planImportMatch({
      mode: "separate",
      overheadFilename: "20261005_2100_game.mp4",
      sideFilename: "side.mp4",
      overheadWidth: 1920,
      overheadHeight: 1080,
      sideWidth: 1920,
      sideHeight: 1080,
      overheadLastFrame: 900,
      sideLastFrame: 900,
      fps: 30,
      sourceStartFrame: 0,
      sourceEndFrame: 900,
      importedAtMs: 100,
      existingFolderNames: [],
      displayNames: emptyNames,
    });
    expect(plan.ok).toBe(true);
    if (!plan.ok) return;
    expect(plan.record.analysis.positioning).toBe("waiting");
    expect(plan.record.matchDateTime?.hour).toBe(21);
    expect(plan.record.endFrame).toBe(900);
    expect(plan.record.displayNames.left).toHaveLength(4);
  });

  it("creates parallel plan from measured parallel source", () => {
    const plan = planImportMatch({
      mode: "parallel",
      sourceFilename: "20261005_2100_dual.mp4",
      sourceWidth: 3840,
      sourceHeight: 1080,
      sourceLastFrame: 500,
      fps: 30,
      sourceStartFrame: 100,
      sourceEndFrame: 400,
      importedAtMs: 1,
      existingFolderNames: [],
      displayNames: emptyNames,
    });
    expect(plan.ok).toBe(true);
    if (!plan.ok) return;
    expect(plan.mode).toBe("parallel");
    expect(plan.record.resolution).toBe("fhd");
    expect(plan.record.startFrame).toBe(0);
    expect(plan.record.endFrame).toBe(300);
  });

  it("rejects invalid parallel resolution", () => {
    const plan = planImportMatch({
      mode: "parallel",
      sourceFilename: "x.mp4",
      sourceWidth: 1920,
      sourceHeight: 1080,
      sourceLastFrame: 10,
      fps: 30,
      sourceStartFrame: 0,
      sourceEndFrame: 10,
      importedAtMs: 1,
      existingFolderNames: [],
      displayNames: emptyNames,
    });
    expect(plan).toEqual({ ok: false, reason: "invalid-parallel-resolution" });
  });

  it("rejects non fhd/4k separate resolution", () => {
    const plan = planImportMatch({
      mode: "separate",
      overheadFilename: "a.mp4",
      sideFilename: "b.mp4",
      overheadWidth: 1280,
      overheadHeight: 720,
      sideWidth: 1280,
      sideHeight: 720,
      overheadLastFrame: 10,
      sideLastFrame: 10,
      fps: 30,
      sourceStartFrame: 0,
      sourceEndFrame: 10,
      importedAtMs: 1,
      existingFolderNames: [],
      displayNames: emptyNames,
    });
    expect(plan).toEqual({ ok: false, reason: "invalid-resolution" });
  });

  it("rejects separate bounds when shorter side ends early", () => {
    const plan = planImportMatch({
      mode: "separate",
      overheadFilename: "a.mp4",
      sideFilename: "b.mp4",
      overheadWidth: 1920,
      overheadHeight: 1080,
      sideWidth: 1920,
      sideHeight: 1080,
      overheadLastFrame: 900,
      sideLastFrame: 400,
      fps: 30,
      sourceStartFrame: 0,
      sourceEndFrame: 500,
      importedAtMs: 1,
      existingFolderNames: [],
      displayNames: emptyNames,
    });
    expect(plan).toEqual({ ok: false, reason: "separate-bounds-not-in-both" });
  });

  it("rejects invalid extension", () => {
    const plan = planImportMatch({
      mode: "separate",
      overheadFilename: "a.mov",
      sideFilename: "b.mp4",
      overheadWidth: 1920,
      overheadHeight: 1080,
      sideWidth: 1920,
      sideHeight: 1080,
      overheadLastFrame: 1,
      sideLastFrame: 1,
      fps: 30,
      sourceStartFrame: 0,
      sourceEndFrame: 1,
      importedAtMs: 1,
      existingFolderNames: [],
      displayNames: emptyNames,
    });
    expect(plan.ok).toBe(false);
  });
});
