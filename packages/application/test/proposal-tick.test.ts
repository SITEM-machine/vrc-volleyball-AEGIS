import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { initialAnalysisAfterImport } from "@vrc-volleyball/domain";
import { createNodePositioningStore } from "@vrc-volleyball/infrastructure/positioning-files";
import { MATCH_MARKER_KIND, type MatchFps } from "@vrc-volleyball/domain";
import type { MatchRecord } from "@vrc-volleyball/infrastructure";
import { syntheticPositioningFrame } from "@vrc-volleyball/positioning";
import { tickProposalIfRunning } from "../src/proposal-tick.js";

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
      positioning: "idle",
      proposal: "running",
    },
  };
}

describe("tickProposalIfRunning", () => {
  it("writes provisional rallies and completes proposal stage", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "vrc-prop-"));
    const store = createNodePositioningStore();
    const record = sampleRecord(149);
    const frames = Array.from({ length: 150 }, (_, f) =>
      syntheticPositioningFrame(f, "fhd"),
    );
    await store.appendFrames(root, frames);

    const entries = [
      {
        matchId: root,
        importedAtMs: 1,
        analysis: {
          ...initialAnalysisAfterImport(),
          positioning: "idle" as const,
          proposal: "running" as const,
        },
      },
    ];

    const result = await tickProposalIfRunning(
      entries,
      root,
      record,
      root,
      store,
      5000,
    );

    expect(result.recordPatch?.rallies.length).toBeGreaterThan(0);
    expect(result.recordPatch?.rallies[0]?.provisional).toBe(true);
    expect(result.recordPatch?.analysis.proposal).toBe("idle");

    await rm(root, { recursive: true, force: true });
  });
});
