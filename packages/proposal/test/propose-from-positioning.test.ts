import { describe, expect, it } from "vitest";
import type { StoredPositioningFrame } from "@vrc-volleyball/domain";
import { sideLayoutRefs } from "@vrc-volleyball/domain";
import { proposeRalliesFromPositioning } from "../src/propose-from-positioning.js";

const Q = {
  left: {
    q1: { x: 520, y: 650 },
    q2: { x: 700, y: 400 },
    q3: { x: 700, y: 650 },
  },
  right: {
    q0: { x: 1220, y: 400 },
    q1: { x: 1220, y: 650 },
    q2: { x: 1400, y: 400 },
    q3: { x: 1400, y: 650 },
  },
} as const;

function leftServeFormation(frame: number): StoredPositioningFrame {
  const refs = sideLayoutRefs("fhd");
  return {
    frame,
    heads: [
      {
        trackIndex: 0,
        side: "left",
        overhead: null,
        sideView: null,
        heightPx: null,
        occludedOnSide: false,
      },
      {
        trackIndex: 1,
        side: "left",
        overhead: Q.left.q1,
        sideView: null,
        heightPx: null,
        occludedOnSide: false,
      },
      {
        trackIndex: 2,
        side: "left",
        overhead: Q.left.q2,
        sideView: null,
        heightPx: null,
        occludedOnSide: false,
      },
      {
        trackIndex: 3,
        side: "left",
        overhead: Q.left.q3,
        sideView: null,
        heightPx: null,
        occludedOnSide: false,
      },
      {
        trackIndex: 0,
        side: "right",
        overhead: Q.right.q0,
        sideView: null,
        heightPx: null,
        occludedOnSide: false,
      },
      {
        trackIndex: 1,
        side: "right",
        overhead: Q.right.q1,
        sideView: null,
        heightPx: null,
        occludedOnSide: false,
      },
      {
        trackIndex: 2,
        side: "right",
        overhead: Q.right.q2,
        sideView: null,
        heightPx: null,
        occludedOnSide: false,
      },
      {
        trackIndex: 3,
        side: "right",
        overhead: Q.right.q3,
        sideView: null,
        heightPx: null,
        occludedOnSide: false,
      },
    ],
    ball: {
      overhead: { x: 600, y: 500 },
      sideView: { x: refs.netX - 100, y: refs.floorYAtNet - 100 },
      heightPx: 120,
    },
  };
}

function floorFrame(frame: number): StoredPositioningFrame {
  const refs = sideLayoutRefs("fhd");
  const base = leftServeFormation(frame);
  return {
    ...base,
    ball: {
      overhead: { x: 600, y: 520 },
      sideView: { x: refs.netX - 80, y: refs.floorYAtNet - 4 },
      heightPx: 10,
    },
  };
}

describe("proposeRalliesFromPositioning", () => {
  it("proposes a provisional rally from serve formation to floor contact", async () => {
    const frames: StoredPositioningFrame[] = [];
    for (let f = 0; f <= 40; f++) {
      if (f === 35) frames.push(floorFrame(f));
      else frames.push(leftServeFormation(f));
    }

    const rallies = await proposeRalliesFromPositioning({
      frames,
      resolution: "fhd",
      startFrame: 0,
      endFrame: 40,
      displayNames: { left: ["A", "B", "C", "D"], right: ["E", "F", "G", "H"] },
    });

    expect(rallies).toHaveLength(1);
    expect(rallies[0]?.provisional).toBe(true);
    expect(rallies[0]?.endFrame).toBe(35);
    expect(rallies[0]?.outcome.scoringSide).toBe("right");
  });
});
