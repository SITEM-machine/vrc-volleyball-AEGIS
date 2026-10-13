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

/** ADR 0079: 欠け試合を開いたときの案内 */
export function requiredMatchFileLabelJa(file: RequiredMatchFile): string {
  switch (file) {
    case "marker":
      return "match.json（印）";
    case "overheadVideo":
      return "overhead.mp4（見下ろし）";
    case "sideVideo":
      return "side.mp4（横）";
  }
}

export function formatMissingMatchFilesJa(
  missing: RequiredMatchFile[],
): string {
  if (missing.length === 0) return "";
  return missing.map(requiredMatchFileLabelJa).join("、");
}
