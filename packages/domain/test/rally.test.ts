import { describe, expect, it } from "vitest";
import {
  deleteRally,
  formatRallyListRow,
  insertRally,
  markRallyCorrected,
  recomputeScores,
  type Rally,
} from "../src/rally.js";

const base = (id: string, side: "left" | "right"): Rally => ({
  id,
  startFrame: 0,
  endFrame: 10,
  plays: [],
  provisional: true,
  markedCorrected: false,
  outcome: {
    kind: "spike",
    displayName: "しなの",
    scoringSide: side,
  },
});

describe("recomputeScores", () => {
  it("recomputes after delete", () => {
    const rallies = [base("1", "left"), base("2", "right")];
    const afterDelete = deleteRally(rallies, 0);
    expect(recomputeScores(afterDelete)).toEqual([{ left: 0, right: 1 }]);
  });

  it("recomputes after insert", () => {
    const rallies = [base("1", "left")];
    const inserted = insertRally(rallies, 1, base("2", "left"));
    expect(recomputeScores(inserted)).toEqual([
      { left: 1, right: 0 },
      { left: 2, right: 0 },
    ]);
  });
});

describe("formatRallyListRow", () => {
  it("shows empty name part when display name is blank", () => {
    expect(
      formatRallyListRow(
        1,
        { left: 1, right: 0 },
        { kind: "spike", displayName: "", scoringSide: "left" },
      ),
    ).toBe("1. 1-0 スパイク");
  });

  it("shows example row", () => {
    expect(
      formatRallyListRow(
        1,
        { left: 1, right: 0 },
        { kind: "spike", displayName: "しなの", scoringSide: "left" },
      ),
    ).toBe("1. 1-0 スパイク しなの");
  });
});

describe("provisional mark", () => {
  it("clears only on explicit corrected", () => {
    const rally = base("1", "left");
    const corrected = markRallyCorrected(rally);
    expect(corrected.provisional).toBe(false);
    expect(corrected.markedCorrected).toBe(true);
  });
});
