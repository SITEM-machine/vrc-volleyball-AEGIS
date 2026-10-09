import type { MatchListAnalysisLabel } from "./analysis-queue.js";
import { ANALYSIS_LABEL_JA } from "./analysis-queue.js";
import type { WallClockDateTime } from "./match-datetime.js";
import { formatWallClockDateTime } from "./match-datetime.js";

export type MatchListRowView = {
  name: string;
  dateTimeText: string | null;
  incomplete: boolean;
  analysisLabel: string | null;
};

/** ADR 0082, 0083, 0084, 0099, 0101 */
export function buildMatchListRowView(input: {
  name: string;
  matchDateTime: WallClockDateTime | null;
  incomplete: boolean;
  analysisLabel: MatchListAnalysisLabel;
}): MatchListRowView {
  return {
    name: input.name,
    dateTimeText: input.matchDateTime
      ? formatWallClockDateTime(input.matchDateTime)
      : null,
    incomplete: input.incomplete,
    analysisLabel: input.analysisLabel
      ? ANALYSIS_LABEL_JA[input.analysisLabel]
      : null,
  };
}
