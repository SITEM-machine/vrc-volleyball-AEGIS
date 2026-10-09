import {
  MATCH_MARKER_KIND,
  type MatchFps,
  type VideoResolution,
} from "@vrc-volleyball/domain";
import type { WallClockDateTime } from "@vrc-volleyball/domain";
import type { MatchAnalysisState } from "@vrc-volleyball/domain";
import type { Rally } from "@vrc-volleyball/domain";

export type MatchRecord = {
  marker: typeof MATCH_MARKER_KIND;
  schemaVersion: 1;
  name: string;
  importedAtMs: number;
  matchDateTime: WallClockDateTime | null;
  lastOpenedAtMs: number | null;
  fps: MatchFps;
  resolution: VideoResolution;
  startFrame: number;
  endFrame: number;
  rallies: Rally[];
  analysis: Omit<
    MatchAnalysisState,
    "matchId" | "importedAtMs"
  >;
};

export function createEmptyAnalysisState(): MatchRecord["analysis"] {
  return {
    positioning: "idle",
    proposal: "idle",
    stoppedByUser: false,
    interruptedOnExit: false,
  };
}

export function isMatchRecord(value: unknown): value is MatchRecord {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return v.marker === MATCH_MARKER_KIND && v.schemaVersion === 1;
}
