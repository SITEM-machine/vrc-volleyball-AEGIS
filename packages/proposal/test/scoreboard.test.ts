import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  ralliesFromScoreReads,
  recomputeScores,
  scorePointsFromReads,
} from "@vrc-volleyball/domain";
import { readScoreSide, readScoreTimeline } from "../src/scoreboard.js";

const dir = path.dirname(fileURLToPath(import.meta.url));
const raw = readFileSync(path.join(dir, "fixtures/scoreboard-fhd.bin"));
const W = 200;
const H = 32;
const STRIDE = W * H * 3;

function crop(index: number): Uint8Array {
  const start = index * STRIDE;
  return new Uint8Array(raw.buffer, raw.byteOffset + start, STRIDE);
}

function read(index: number): [number | null, number | null] {
  return [readScoreSide(crop(index), W, H, "L"), readScoreSide(crop(index), W, H, "R")];
}

describe("scoreboard", () => {
  it("reads 0-0, 4-5, 6-12, and 7-15 from side-camera crops as shown", () => {
    expect(read(0)).toEqual([0, 0]);
    expect(read(1)).toEqual([4, 5]);
    expect(read(2)).toEqual([6, 12]);
    expect(read(3)).toEqual([7, 15]);
  });

  it("reads 05-09 and 05-10 from the sampled match", () => {
    const full = gunzipSync(readFileSync(path.join(dir, "fixtures/scores2.raw.gz")));
    const at = (i: number) => full.subarray(i * STRIDE, (i + 1) * STRIDE);
    expect([readScoreSide(at(315), W, H, "L"), readScoreSide(at(315), W, H, "R")]).toEqual([5, 9]);
    expect([readScoreSide(at(345), W, H, "L"), readScoreSide(at(345), W, H, "R")]).toEqual([5, 10]);
  });

  it("reads the sampled match as 7-15, which is 22 rallies", () => {
    const full = gunzipSync(readFileSync(path.join(dir, "fixtures/scores2.raw.gz")));
    const reads = readScoreTimeline(new Uint8Array(full), W, H, 30);
    expect(reads.at(-1)).toMatchObject({ left: 7, right: 15 });
    const rallies = ralliesFromScoreReads(reads);
    expect(rallies).toHaveLength(22);
    expect(recomputeScores(rallies).at(-1)).toEqual({ left: 7, right: 15 });
    expect(scorePointsFromReads(reads).every((p) => p.points === 1)).toBe(true);
  });
});
