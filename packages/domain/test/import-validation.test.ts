import { describe, expect, it } from "vitest";
import { validateImportVideos } from "../src/import-validation.js";

describe("validateImportVideos", () => {
  it("accepts fhd pair at 30fps", () => {
    expect(
      validateImportVideos({
        overheadFilename: "a.mp4",
        sideFilename: "b.mp4",
        overheadWidth: 1920,
        overheadHeight: 1080,
        sideWidth: 1920,
        sideHeight: 1080,
        declaredFps: 30,
      }),
    ).toEqual({ ok: true, resolution: "fhd", fps: 30 });
  });

  it("rejects non-mp4", () => {
    expect(
      validateImportVideos({
        overheadFilename: "a.mov",
        sideFilename: "b.mp4",
        overheadWidth: 1920,
        overheadHeight: 1080,
        sideWidth: 1920,
        sideHeight: 1080,
        declaredFps: 30,
      }).ok,
    ).toBe(false);
  });

  it("rejects mixed resolution", () => {
    expect(
      validateImportVideos({
        overheadFilename: "a.mp4",
        sideFilename: "b.mp4",
        overheadWidth: 1920,
        overheadHeight: 1080,
        sideWidth: 3840,
        sideHeight: 2160,
        declaredFps: 30,
      }),
    ).toEqual({ ok: false, reason: "mixed-resolution" });
  });
});
