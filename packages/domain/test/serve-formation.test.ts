import { describe, expect, it } from "vitest";
import { evaluateServeFormation, type FormationPlayer } from "../src/serve-formation.js";
import type { MasCell } from "../src/mas.js";

function onCourt(
  side: MasCell["side"],
  vertical: number,
  horizontal: number,
): MasCell {
  return { side, vertical, horizontal };
}

function quadrantPlayers(side: MasCell["side"]): FormationPlayer[] {
  return [
    { trackIndex: 0, mas: onCourt(side, 5, 5) },
    { trackIndex: 1, mas: onCourt(side, 5, 14) },
    { trackIndex: 2, mas: onCourt(side, 14, 5) },
    { trackIndex: 3, mas: onCourt(side, 14, 14) },
  ];
}

function servingSidePlayers(side: MasCell["side"]): FormationPlayer[] {
  return [
    { trackIndex: 0, mas: null },
    { trackIndex: 1, mas: onCourt(side, 5, 14) },
    { trackIndex: 2, mas: onCourt(side, 14, 5) },
    { trackIndex: 3, mas: onCourt(side, 14, 14) },
  ];
}

describe("evaluateServeFormation", () => {
  it("accepts first rally when one side has exactly one server off court", () => {
    const left = servingSidePlayers("left");
    const right = quadrantPlayers("right");
    const r = evaluateServeFormation(left, right, "first-rally");
    expect(r).toEqual({
      ok: true,
      servingSide: "left",
      serverTrackIndex: 0,
    });
  });

  it("rejects when serve side has zero or two off court", () => {
    const left = quadrantPlayers("left");
    const right = quadrantPlayers("right");
    expect(evaluateServeFormation(left, right, "first-rally")).toEqual({
      ok: false,
    });
  });

  it("accepts known serving side after first rally", () => {
    const left = servingSidePlayers("left");
    const right = quadrantPlayers("right");
    const r = evaluateServeFormation(left, right, "left");
    expect(r.ok).toBe(true);
  });
});
