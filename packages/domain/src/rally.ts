import type { Play } from "./play.js";

export type Side = "left" | "right";

export type RallyOutcomeKind = "spike" | "block" | "serve" | "miss";

export type RallyOutcome = {
  /** null は結末がまだ無い（ADR 0179 の補ったラリーなど） */
  kind: RallyOutcomeKind | null;
  /** 表示名。空なら ADR 0135 で行は空欄 */
  displayName: string;
  scoringSide: Side;
};

export type Rally = {
  id: string;
  /** null は映像の区間を持たない（ADR 0180）。開いてもシークしない */
  startFrame: number | null;
  endFrame: number | null;
  outcome: RallyOutcome;
  /** ラリー内プレー（提案。ADR 0127） */
  plays: Play[];
  /** ADR 0117–0119: 提案由来で人が直し済みにしていない */
  provisional: boolean;
  /** 人が明示的に直し済みにした（仮を外す条件） */
  markedCorrected: boolean;
};

export type ScorePair = { left: number; right: number };

const OUTCOME_LABEL: Record<RallyOutcomeKind, string> = {
  spike: "スパイク",
  block: "ブロック",
  serve: "サーブ",
  miss: "ミス",
};

export function outcomeLabel(kind: RallyOutcomeKind | null): string {
  return kind == null ? "" : OUTCOME_LABEL[kind];
}

export function renumberRallies(rallies: Rally[]): Rally[] {
  return rallies;
}

/** ADR 0113, 0114 */
export function recomputeScores(
  rallies: Rally[],
  initial: ScorePair = { left: 0, right: 0 },
): ScorePair[] {
  const scores: ScorePair[] = [];
  let current = { ...initial };
  for (const rally of rallies) {
    if (rally.outcome.scoringSide === "left") current.left += 1;
    else current.right += 1;
    scores.push({ ...current });
  }
  return scores;
}

export function insertRally(
  rallies: Rally[],
  index: number,
  rally: Rally,
): Rally[] {
  const next = [...rallies];
  next.splice(index, 0, rally);
  return next;
}

export function deleteRally(rallies: Rally[], index: number): Rally[] {
  return rallies.filter((_, i) => i !== index);
}

/** ADR 0109, 0135 */
export function formatRallyListRow(
  number: number,
  scoreAfter: ScorePair,
  outcome: RallyOutcome,
): string {
  const score = `${scoreAfter.left}-${scoreAfter.right}`;
  const label = outcomeLabel(outcome.kind);
  const name = outcome.displayName.trim();
  return [`${number}.`, score, label, name].filter((p) => p !== "").join(" ");
}

export function markRallyCorrected(rally: Rally): Rally {
  return {
    ...rally,
    markedCorrected: true,
    provisional: false,
  };
}

export function updateRallyOutcome(
  rally: Rally,
  outcome: RallyOutcome,
  keepProvisionalUnlessCorrected: true,
): Rally {
  return {
    ...rally,
    outcome,
    provisional: keepProvisionalUnlessCorrected
      ? rally.provisional && !rally.markedCorrected
      : rally.provisional,
  };
}

export function prevRallyIndex(current: number): number | null {
  return current > 0 ? current - 1 : null;
}

export function nextRallyIndex(
  current: number,
  rallyCount: number,
): number | null {
  return current < rallyCount - 1 ? current + 1 : null;
}
