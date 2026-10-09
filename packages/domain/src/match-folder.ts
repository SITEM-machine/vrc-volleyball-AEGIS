/** アプリが書いた印（試合フォルダのマーカー） */
export const MATCH_MARKER_FILENAME = "match.json";

export const OVERHEAD_VIDEO_FILENAME = "overhead.mp4";
export const SIDE_VIDEO_FILENAME = "side.mp4";

export const MATCH_MARKER_KIND = "vrc-volleyball-match" as const;

export type RequiredMatchFile =
  | "marker"
  | "overheadVideo"
  | "sideVideo";

export function missingRequiredMatchFiles(existing: {
  hasMarker: boolean;
  hasOverheadVideo: boolean;
  hasSideVideo: boolean;
}): RequiredMatchFile[] {
  const missing: RequiredMatchFile[] = [];
  if (!existing.hasMarker) missing.push("marker");
  if (!existing.hasOverheadVideo) missing.push("overheadVideo");
  if (!existing.hasSideVideo) missing.push("sideVideo");
  return missing;
}

export function isMatchIncomplete(existing: {
  hasMarker: boolean;
  hasOverheadVideo: boolean;
  hasSideVideo: boolean;
}): boolean {
  return missingRequiredMatchFiles(existing).length > 0;
}
