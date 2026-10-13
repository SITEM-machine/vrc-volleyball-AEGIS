import { describe, expect, it } from "vitest";
import { createInitialCheckpoint } from "../src/contract.js";
import { runPositioningBatch } from "../src/worker.js";

describe("runPositioningBatch", () => {
  it("advances checkpoint and completes at end frame", () => {
    const start = 0;
    const end = 50;
    let checkpoint = createInitialCheckpoint(start);
    let complete = false;
    while (!complete) {
      const batch = runPositioningBatch({
        checkpoint,
        startFrame: start,
        endFrame: end,
        resolution: "fhd",
        maxFrames: 30,
      });
      checkpoint = batch.checkpoint;
      complete = batch.complete;
    }
    expect(checkpoint.nextFrame).toBe(end + 1);
    expect(complete).toBe(true);
  });
});
