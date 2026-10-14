import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { initialAnalysisAfterImport } from "@vrc-volleyball/domain";
import { createNodePositioningStore } from "@vrc-volleyball/infrastructure/positioning-files";
import { MATCH_MARKER_KIND, type MatchFps } from "@vrc-volleyball/domain";
import type { MatchRecord } from "@vrc-volleyball/infrastructure";
import { tickPositioningIfRunning } from "../src/positioning-tick.js";

function sampleRecord(endFrame: number): MatchRecord {
  return {
    marker: MATCH_MARKER_KIND,
    schemaVersion: 1,
    name: "test",
    importedAtMs: 1,
    matchDateTime: null,
    lastOpenedAtMs: null,
    fps: 30 as MatchFps,
    resolution: "fhd",
    startFrame: 0,
    endFrame,
    displayNames: { left: [], right: [] },
    rallies: [],
    analysis: {
      ...initialAnalysisAfterImport(),
      positioning: "running",
    },
  };
}

describe("tickPositioningIfRunning", () => {
  it("writes checkpoint and resumes from saved nextFrame", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "vrc-pos-"));
    const store = createNodePositioningStore();
    const record = sampleRecord(45);
    const entries = [
      {
        matchId: root,
        importedAtMs: 1,
        analysis: {
          ...initialAnalysisAfterImport(),
          positioning: "running" as const,
          positioningLastFrame: null,
        },
      },
    ];

    const first = await tickPositioningIfRunning(
      entries,
      root,
      record,
      root,
      store,
      1000,
    );
    expect(first.recordPatch?.positioningLastFrame).toBe(29);

    const second = await tickPositioningIfRunning(
      first.entries,
      root,
      record,
      root,
      store,
      2000,
    );
    expect(second.recordPatch?.positioning).toBe("idle");

    await rm(root, { recursive: true, force: true });
  });
});
