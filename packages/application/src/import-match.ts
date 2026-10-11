import {
  initialAnalysisAfterImport,
  parseMatchDateTimeFromOverheadFilename,
  matchFolderNameFromOverheadFilename,
  uniqueFolderName,
  type MatchFps,
  type VideoResolution,
  validateImportVideos,
} from "@vrc-volleyball/domain";
import { MATCH_MARKER_KIND } from "@vrc-volleyball/domain";
import type { MatchRecord } from "@vrc-volleyball/infrastructure";

export type ImportMatchRequest = {
  overheadFilename: string;
  sideFilename: string;
  resolution: VideoResolution;
  fps: MatchFps;
  startFrame: number;
  endFrame: number;
  importedAtMs: number;
  existingFolderNames: string[];
};

export type ImportMatchPlan =
  | {
      ok: true;
      folderName: string;
      record: MatchRecord;
    }
  | { ok: false; reason: string };

export function planImportMatch(req: ImportMatchRequest): ImportMatchPlan {
  const dims =
    req.resolution === "fhd"
      ? { w: 1920, h: 1080 }
      : { w: 3840, h: 2160 };

  const validation = validateImportVideos({
    overheadFilename: req.overheadFilename,
    sideFilename: req.sideFilename,
    overheadWidth: dims.w,
    overheadHeight: dims.h,
    sideWidth: dims.w,
    sideHeight: dims.h,
    declaredFps: req.fps,
  });

  if (!validation.ok) {
    return { ok: false, reason: validation.reason };
  }

  if (req.endFrame < req.startFrame) {
    return { ok: false, reason: "end-before-start" };
  }

  const baseName = matchFolderNameFromOverheadFilename(req.overheadFilename);
  const folderName = uniqueFolderName(baseName, req.existingFolderNames);

  const record: MatchRecord = {
    marker: MATCH_MARKER_KIND,
    schemaVersion: 1,
    name: folderName,
    importedAtMs: req.importedAtMs,
    matchDateTime: parseMatchDateTimeFromOverheadFilename(req.overheadFilename),
    lastOpenedAtMs: null,
    fps: validation.fps,
    resolution: validation.resolution,
    startFrame: req.startFrame,
    endFrame: req.endFrame,
    rallies: [],
    analysis: initialAnalysisAfterImport(),
  };

  return { ok: true, folderName, record };
}
