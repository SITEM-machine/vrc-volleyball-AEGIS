import { describe, expect, it } from "vitest";
import {
  applyOccludedHeightRules,
  heightPxFromSidePoint,
} from "../src/positioning-height.js";
import { sideLayoutRefs } from "../src/mas.js";

describe("applyOccludedHeightRules", () => {
  it("copies occluder height and side x (ADR 0004)", () => {
    const refs = sideLayoutRefs("fhd");
    const occluderSide = { x: 800, y: refs.floorYAtNet - 20 };
    const heads = applyOccludedHeightRules(
      [
        {
          trackIndex: 0,
          side: "left",
          overhead: { x: 400, y: 400 },
          sideView: occluderSide,
          heightPx: null,
          occludedOnSide: false,
        },
        {
          trackIndex: 1,
          side: "left",
          overhead: { x: 410, y: 420 },
          sideView: null,
          heightPx: null,
          occludedOnSide: true,
        },
      ],
      refs,
    );
    const occluded = heads.find((h) => h.trackIndex === 1);
    expect(occluded?.heightPx).toBe(heightPxFromSidePoint(refs, occluderSide));
    expect(occluded?.sideView?.x).toBe(occluderSide.x);
  });
});
