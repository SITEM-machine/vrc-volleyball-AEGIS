import type { MasCell } from "./mas.js";
import { isOnCourt } from "./mas.js";
import type { Side } from "./rally.js";

/** ADR 0039: 片面 18×18 を 2×2 の 9×9 区画 */
export type Quadrant = 0 | 1 | 2 | 3;

export function masQuadrant(cell: MasCell): Quadrant {
  const nearNet = cell.vertical <= 9;
  const upperHalf = cell.horizontal <= 9;
  if (nearNet && upperHalf) return 0;
  if (nearNet && !upperHalf) return 1;
  if (!nearNet && upperHalf) return 2;
  return 3;
}

export type FormationPlayer = {
  trackIndex: number;
  mas: MasCell | null;
};

function offCourtTrackIndices(players: FormationPlayer[]): number[] {
  return players
    .filter((p) => p.mas == null || !isOnCourt(p.mas))
    .map((p) => p.trackIndex);
}

function distinctQuadrantsOnCourt(
  players: FormationPlayer[],
): Set<Quadrant> | null {
  const onCourt = players.filter((p) => p.mas != null && isOnCourt(p.mas));
  if (onCourt.length !== 4) return null;
  const quads = new Set(onCourt.map((p) => masQuadrant(p.mas!)));
  return quads.size === 4 ? quads : null;
}

export type ServeFormationOk = {
  ok: true;
  servingSide: Side;
  serverTrackIndex: number;
};

export type ServeFormationResult = ServeFormationOk | { ok: false };

/**
 * ADR 0037–0041, 0038: サーブ時配置が揃ったフレームか。
 * `expectedServingSide` が `first-rally` のときはコート外1人のサイドをサーブ側とする。
 */
export function evaluateServeFormation(
  left: FormationPlayer[],
  right: FormationPlayer[],
  expectedServingSide: Side | "first-rally",
): ServeFormationResult {
  let servingSide: Side;
  if (expectedServingSide === "first-rally") {
    const leftOff = offCourtTrackIndices(left);
    const rightOff = offCourtTrackIndices(right);
    if (leftOff.length === 1 && rightOff.length === 0) {
      servingSide = "left";
    } else if (rightOff.length === 1 && leftOff.length === 0) {
      servingSide = "right";
    } else {
      return { ok: false };
    }
  } else {
    servingSide = expectedServingSide;
  }

  const servePlayers = servingSide === "left" ? left : right;
  const receivePlayers = servingSide === "left" ? right : left;

  const offCourt = offCourtTrackIndices(servePlayers);
  if (offCourt.length !== 1) return { ok: false };

  const onCourtServe = servePlayers.filter(
    (p) => p.mas != null && isOnCourt(p.mas),
  );
  if (onCourtServe.length !== 3) return { ok: false };
  const serveQuads = new Set(
    onCourtServe.map((p) => masQuadrant(p.mas!)),
  );
  if (serveQuads.size !== 3) return { ok: false };
  if (!distinctQuadrantsOnCourt(receivePlayers)) return { ok: false };

  return {
    ok: true,
    servingSide,
    serverTrackIndex: offCourt[0]!,
  };
}
