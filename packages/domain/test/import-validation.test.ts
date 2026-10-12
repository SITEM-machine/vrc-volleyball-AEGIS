import { describe, expect, it } from "vitest";
import {
  initialImportFps,
  validateImportVideos,
  validateParallelImportSource,
} from "../src/import-validation.js";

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

  it("rejects invalid parallel resolution", () => {
    expect(
      validateParallelImportSource({
        filename: "dual.mp4",
        width: 1920,
        height: 1080,
        declaredFps: 30,
      }),
    ).toEqual({ ok: false, reason: "invalid-parallel-resolution" });
  });

  it("accepts parallel fhd source", () => {
    expect(
      validateParallelImportSource({
        filename: "dual.mp4",
        width: 3840,
        height: 1080,
        declaredFps: 60,
      }),
    ).toEqual({ ok: true, resolution: "fhd" });
  });

  it("picks lower metadata fps for separate pair", () => {
    expect(initialImportFps(60, 30)).toBe(30);
    expect(initialImportFps(null, null)).toBe(30);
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
