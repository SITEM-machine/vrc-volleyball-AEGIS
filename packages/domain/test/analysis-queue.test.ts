import { describe, expect, it } from "vitest";
import {
  createQueueAfterImport,
  onAppExit,
  onAppLaunch,
  resumeAnalysis,
  stopAnalysis,
} from "../src/analysis-queue.js";

describe("analysis queue", () => {
  it("runs one match at a time fifo", () => {
    let state = createQueueAfterImport(
      { matches: [], activeMatchId: null },
      "a",
      100,
    );
    expect(state.activeMatchId).toBe("a");

    state = createQueueAfterImport(state, "b", 200);
    expect(state.activeMatchId).toBe("a");
    expect(state.matches.find((m) => m.matchId === "b")?.positioning).toBe(
      "waiting",
    );
  });

  it("frees slot when user stops and manual resume goes to front", () => {
    let state = createQueueAfterImport(
      { matches: [], activeMatchId: null },
      "a",
      100,
    );
    state = createQueueAfterImport(state, "b", 200);
    state = stopAnalysis(state, "a");
    expect(state.activeMatchId).toBe("b");

    state = resumeAnalysis(state, "a");
    expect(state.matches[0]?.matchId).toBe("a");
  });

  it("auto-resumes interrupted on launch but not user stop", () => {
    let state = createQueueAfterImport(
      { matches: [], activeMatchId: null },
      "a",
      100,
    );
    state = onAppExit(state);
    expect(state.matches[0]?.interruptedOnExit).toBe(true);

    state = onAppLaunch(state);
    expect(state.activeMatchId).toBe("a");

    state = stopAnalysis(state, "a");
    state = onAppExit(state);
    state = onAppLaunch(state);
    expect(state.activeMatchId).not.toBe("a");
  });
});
