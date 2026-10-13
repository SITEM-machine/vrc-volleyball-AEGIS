import { describe, expect, it } from "vitest";
import {
  completePositioningStage,
  enqueueImportedMatch,
  initialAnalysisAfterImport,
  reconcileQueueOnLaunch,
  tickAnalysisWorker,
} from "../src/analysis-sync.js";

describe("enqueueImportedMatch", () => {
  it("starts positioning on first import", () => {
    const result = enqueueImportedMatch([], null, "/m/a", 1000);
    expect(result.activeMatchId).toBe("/m/a");
    expect(result.entries[0]?.analysis.positioning).toBe("running");
  });

  it("does not duplicate when match already in entries", () => {
    const entries = [
      {
        matchId: "/m/a",
        importedAtMs: 1000,
        analysis: initialAnalysisAfterImport(),
      },
    ];
    const r = enqueueImportedMatch(entries, null, "/m/a", 1000);
    expect(r.entries).toHaveLength(1);
    expect(r.entries[0]?.analysis.positioning).toBe("running");
  });

  it("queues second import while first runs", () => {
    let r = enqueueImportedMatch([], null, "/m/a", 1000);
    r = enqueueImportedMatch(r.entries, r.activeMatchId, "/m/b", 2000);
    expect(r.activeMatchId).toBe("/m/a");
    const b = r.entries.find((e) => e.matchId === "/m/b");
    expect(b?.analysis.positioning).toBe("waiting");
  });
});

describe("tickAnalysisWorker", () => {
  it("advances proposal after positioning is complete", () => {
    let r = enqueueImportedMatch([], null, "/m/a", 1000);
    r = completePositioningStage(
      r.entries,
      r.activeMatchId,
      "/m/a",
      5000,
    );
    const a = r.entries.find((e) => e.matchId === "/m/a");
    expect(a?.analysis.positioning).toBe("idle");
    expect(a?.analysis.proposal).toBe("running");

    r = tickAnalysisWorker(r.entries, r.activeMatchId, 7000, 1000);
    const done = r.entries.find((e) => e.matchId === "/m/a");
    expect(done?.analysis.proposal).toBe("idle");
    expect(r.activeMatchId).toBeNull();
  });
});

describe("reconcileQueueOnLaunch", () => {
  it("resumes interrupted positioning", () => {
    const entries = [
      {
        matchId: "/m/a",
        importedAtMs: 1,
        analysis: {
          ...initialAnalysisAfterImport(),
          positioning: "stopped" as const,
          interruptedOnExit: true,
          positioningLastFrame: null,
        },
      },
    ];
    const r = reconcileQueueOnLaunch(entries, null);
    expect(r.entries[0]?.analysis.positioning).toBe("running");
    expect(r.activeMatchId).toBe("/m/a");
  });
});
