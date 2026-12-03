import { describe, expect, it } from "vitest";
import { formatRallyListRow, recomputeScores } from "../src/rally.js";
import {
  ralliesFromScoreReads,
  scorePointsFromReads,
  type ScoreRead,
} from "../src/score-rallies.js";

/** 各表示を2回ずつ読む（続いて見えた変化）。 */
function climb(left: number, right: number): ScoreRead[] {
  const reads: ScoreRead[] = [{ frame: 0, left: 0, right: 0 }];
  let l = 0;
  let r = 0;
  let frame = 30;
  while (l < left || r < right) {
    if (l < left && (l <= r || r >= right)) l += 1;
    else r += 1;
    reads.push({ frame, left: l, right: r });
    reads.push({ frame: frame + 30, left: l, right: r });
    frame += 90;
  }
  return reads;
}

function reads(...pairs: Array<[number | null, number | null]>): ScoreRead[] {
  return pairs.map(([left, right], i) => ({ frame: i * 30, left, right }));
}

describe("scorePointsFromReads", () => {
  it("scores a change only after it persists, at the first frame it was seen (ADR 0177)", () => {
    expect(scorePointsFromReads(reads([0, 0], [0, 1], [0, 1]))).toEqual([
      { frame: 30, side: "right", points: 1 },
    ]);
  });

  it("ignores a number that jumps once and returns (ADR 0177)", () => {
    expect(scorePointsFromReads(reads([0, 0], [0, 1], [0, 0], [0, 0]))).toEqual([]);
  });

  it("ignores a decrease (ADR 0177)", () => {
    expect(scorePointsFromReads(reads([3, 2], [3, 2], [2, 2], [2, 2]))).toEqual([]);
  });

  it("ignores a jump above two without truncating it (ADR 0178)", () => {
    expect(
      scorePointsFromReads(reads([0, 0], [0, 7], [0, 7], [0, 1], [0, 1])),
    ).toEqual([{ frame: 90, side: "right", points: 1 }]);
  });

  it("keeps a two-point jump as one two-point change (ADR 0179)", () => {
    expect(scorePointsFromReads(reads([0, 0], [2, 0], [2, 0]))).toEqual([
      { frame: 30, side: "left", points: 2 },
    ]);
  });

  it("does not score both sides rising in one read (ADR 0181)", () => {
    expect(scorePointsFromReads(reads([0, 0], [1, 1], [1, 1]))).toEqual([]);
  });

  it("re-examines a one-side change that follows a both-sides read (ADR 0181)", () => {
    expect(scorePointsFromReads(reads([0, 0], [1, 1], [0, 1], [0, 1]))).toEqual([
      { frame: 60, side: "right", points: 1 },
    ]);
  });

  it("advances the baseline when both sides rise and persist (ADR 0182)", () => {
    expect(
      scorePointsFromReads(reads([0, 0], [1, 2], [1, 2], [1, 3], [1, 3])),
    ).toEqual([{ frame: 90, side: "right", points: 1 }]);
  });

  it("does not advance the baseline when one side rose above two (ADR 0183)", () => {
    expect(
      scorePointsFromReads(reads([0, 0], [1, 7], [1, 7], [1, 0], [1, 0])),
    ).toEqual([{ frame: 90, side: "left", points: 1 }]);
  });

  it("treats an unreadable side as unchanged", () => {
    expect(scorePointsFromReads(reads([0, 0], [null, 1], [0, 1]))).toEqual([
      { frame: 30, side: "right", points: 1 },
    ]);
  });

  it("skips a read where neither side is readable", () => {
    expect(scorePointsFromReads(reads([0, 0], [0, 1], [null, null], [0, 1]))).toEqual([
      { frame: 30, side: "right", points: 1 },
    ]);
  });
});

describe("ralliesFromScoreReads", () => {
  it("makes 28 rallies when the match ends 13-15", () => {
    const rallies = ralliesFromScoreReads(climb(13, 15));
    expect(rallies).toHaveLength(28);
    expect(recomputeScores(rallies).at(-1)).toEqual({ left: 13, right: 15 });
    expect(rallies.every((r) => r.provisional)).toBe(true);
  });

  it("ends a seen rally at the score-change frame and starts it after the previous end (ADR 0176)", () => {
    const rallies = ralliesFromScoreReads(reads([0, 0], [1, 0], [1, 0], [1, 1], [1, 1]));
    expect(rallies.map((r) => [r.startFrame, r.endFrame])).toEqual([
      [0, 30],
      [31, 90],
    ]);
  });

  it("inserts a frameless rally with no outcome before a two-point jump (ADR 0179, 0180)", () => {
    const rallies = ralliesFromScoreReads(reads([0, 0], [0, 2], [0, 2]));
    expect(rallies).toHaveLength(2);
    const [inserted, seen] = rallies;
    expect(inserted).toMatchObject({
      startFrame: null,
      endFrame: null,
      provisional: true,
      outcome: { kind: null, scoringSide: "right" },
    });
    expect(seen).toMatchObject({ startFrame: 0, endFrame: 30, provisional: true });
    expect(recomputeScores(rallies)).toEqual([
      { left: 0, right: 1 },
      { left: 0, right: 2 },
    ]);
  });

  it("does not catch the list up when the baseline advances (ADR 0182)", () => {
    const rallies = ralliesFromScoreReads(
      reads([0, 0], [1, 1], [1, 1], [2, 1], [2, 1]),
    );
    expect(rallies).toHaveLength(1);
    expect(recomputeScores(rallies)).toEqual([{ left: 1, right: 0 }]);
  });

  it("lists a rally without an outcome as score only", () => {
    const [rally] = ralliesFromScoreReads(reads([0, 0], [1, 0], [1, 0]));
    expect(formatRallyListRow(1, { left: 1, right: 0 }, rally!.outcome)).toBe("1. 1-0");
  });
});
