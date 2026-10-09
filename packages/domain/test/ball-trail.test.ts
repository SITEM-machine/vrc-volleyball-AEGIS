import { describe, expect, it } from "vitest";
import { ballTrailFrameCount } from "../src/ball-trail.js";

describe("ballTrailFrameCount", () => {
  it("is half second", () => {
    expect(ballTrailFrameCount(30)).toBe(15);
    expect(ballTrailFrameCount(60)).toBe(30);
  });
});
