import { describe, expect, it } from "vitest";
import { tacticsOverlayForFrame } from "../src/tactics-board.js";

describe("tacticsOverlayForFrame", () => {
  it("returns null when no frames", () => {
    expect(tacticsOverlayForFrame(null, 0)).toBeNull();
    expect(tacticsOverlayForFrame(new Map(), 0)).toBeNull();
  });

  it("returns overlay for exact frame", () => {
    const overlay = { players: [], ball: null };
    const frames = new Map([[3, overlay]]);
    expect(tacticsOverlayForFrame(frames, 3)).toBe(overlay);
    expect(tacticsOverlayForFrame(frames, 4)).toBeNull();
  });
});
