import type { StoredPositioningFrame } from "@vrc-volleyball/domain";
import type { VideoResolution } from "@vrc-volleyball/domain";
import {
  FRAMES_PER_POSITIONING_TICK,
  type PositioningCheckpoint,
  createInitialCheckpoint,
} from "./contract.js";
import { syntheticPositioningFrame } from "./synthetic-cpu.js";

export type PositioningBatchResult = {
  checkpoint: PositioningCheckpoint;
  appendedFrames: StoredPositioningFrame[];
  lastCompletedFrame: number | null;
  complete: boolean;
};

export function runPositioningBatch(input: {
  checkpoint: PositioningCheckpoint | null;
  startFrame: number;
  endFrame: number;
  resolution: VideoResolution;
  maxFrames?: number;
}): PositioningBatchResult {
  const checkpoint = input.checkpoint ?? createInitialCheckpoint(input.startFrame);
  let next = checkpoint.nextFrame;
  const appendedFrames: StoredPositioningFrame[] = [];
  const limit = input.maxFrames ?? FRAMES_PER_POSITIONING_TICK;
  let lastCompletedFrame: number | null = null;

  for (let i = 0; i < limit && next <= input.endFrame; i++) {
    const frame = syntheticPositioningFrame(next, input.resolution);
    appendedFrames.push(frame);
    lastCompletedFrame = next;
    next += 1;
  }

  const complete = next > input.endFrame;

  return {
    checkpoint: {
      ...checkpoint,
      nextFrame: complete ? input.endFrame + 1 : next,
    },
    appendedFrames,
    lastCompletedFrame,
    complete,
  };
}
