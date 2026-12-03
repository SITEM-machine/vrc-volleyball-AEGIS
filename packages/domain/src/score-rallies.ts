import type { Rally, ScorePair, Side } from "./rally.js";

/** 横カメラのスコア表示を1回読んだ結果。読めなかった側は null。 */
export type ScoreRead = {
  frame: number;
  left: number | null;
  right: number | null;
};

/** 得点として採用した変化。frame はその変化が最初に見えた読み（ADR 0177）。 */
export type ScorePoint = {
  frame: number;
  side: Side;
  points: 1 | 2;
};

type Change =
  | { kind: "point"; side: Side; points: 1 | 2 }
  | { kind: "baseline" };

function isOneOrTwo(d: number): d is 1 | 2 {
  return d === 1 || d === 2;
}

/** 起点からの変化を、得点・起点だけ進める・無視のどれかに分ける（ADR 0178, 0181, 0183）。 */
function classify(baseline: ScorePair, shown: ScorePair): Change | null {
  const dLeft = shown.left - baseline.left;
  const dRight = shown.right - baseline.right;
  if (dLeft < 0 || dRight < 0) return null;
  if (dLeft > 0 && dRight > 0) {
    return isOneOrTwo(dLeft) && isOneOrTwo(dRight) ? { kind: "baseline" } : null;
  }
  if (isOneOrTwo(dLeft)) return { kind: "point", side: "left", points: dLeft };
  if (isOneOrTwo(dRight)) return { kind: "point", side: "right", points: dRight };
  return null;
}

/** 読めなかった側は、比べる相手の数字と同じとみなす。 */
function fill(read: ScoreRead, ref: ScorePair): ScorePair {
  return { left: read.left ?? ref.left, right: read.right ?? ref.right };
}

function samePair(a: ScorePair, b: ScorePair): boolean {
  return a.left === b.left && a.right === b.right;
}

/**
 * スコア表示の読みから得点を取り出す（ADR 0177–0183）。
 * 同じ新しい表示が次の読みでも続いたときだけ採用する。
 */
export function scorePointsFromReads(reads: ScoreRead[]): ScorePoint[] {
  const ordered = [...reads].sort((a, b) => a.frame - b.frame);
  const points: ScorePoint[] = [];
  let baseline: ScorePair = { left: 0, right: 0 };
  let pending: { shown: ScorePair; frame: number; change: Change } | null = null;

  for (const read of ordered) {
    if (read.left == null && read.right == null) continue;

    if (pending && samePair(fill(read, pending.shown), pending.shown)) {
      if (pending.change.kind === "point") {
        points.push({
          frame: pending.frame,
          side: pending.change.side,
          points: pending.change.points,
        });
      }
      baseline = pending.shown;
      pending = null;
      continue;
    }

    const shown = fill(read, baseline);
    const change = classify(baseline, shown);
    pending = change ? { shown, frame: read.frame, change } : null;
  }

  return points;
}

/**
 * 得点ごとに1点のラリーを作る。2点の変化は、直前にフレームも結末も無い仮ラリーを補う（ADR 0179, 0180）。
 * 見えた変化のラリーは、その変化のフレームで終わる（ADR 0176）。開始はワープ完了が分かるまで、前の終了の次とする。
 */
export function ralliesFromScorePoints(
  points: ScorePoint[],
  firstFrame = 0,
): Rally[] {
  const rallies: Rally[] = [];
  let cursor = firstFrame;
  for (const point of points) {
    if (point.points === 2) {
      rallies.push(provisionalRally(rallies.length + 1, null, null, point.side));
    }
    const start = Math.min(cursor, point.frame);
    rallies.push(provisionalRally(rallies.length + 1, start, point.frame, point.side));
    cursor = point.frame + 1;
  }
  return rallies;
}

export function ralliesFromScoreReads(reads: ScoreRead[], firstFrame = 0): Rally[] {
  return ralliesFromScorePoints(scorePointsFromReads(reads), firstFrame);
}

function provisionalRally(
  number: number,
  startFrame: number | null,
  endFrame: number | null,
  scoringSide: Side,
): Rally {
  return {
    id: `rally-${number}`,
    startFrame,
    endFrame,
    outcome: {
      kind: null,
      displayName: "",
      scoringSide,
    },
    plays: [],
    provisional: true,
    markedCorrected: false,
  };
}
