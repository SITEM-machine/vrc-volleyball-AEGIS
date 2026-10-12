import {
  initialAnalysisAfterImport,
  matchFolderFrameRange,
  parseMatchDateTimeFromOverheadFilename,
  matchFolderNameFromOverheadFilename,
  uniqueFolderName,
  normalizeImportDisplayNames,
  validateImportDisplayNames,
  validateImportBounds,
  validateSeparateImportBounds,
  type MatchFps,
  type VideoResolution,
  validateImportVideos,
  validateParallelImportSource,
} from "@vrc-volleyball/domain";
import { MATCH_MARKER_KIND } from "@vrc-volleyball/domain";
import type { MatchRecord } from "@vrc-volleyball/infrastructure";

export type ImportDisplayNames = {
  left: string[];
  right: string[];
};

type ImportPlanBase = {
  sourceStartFrame: number;
  sourceEndFrame: number;
  fps: MatchFps;
  importedAtMs: number;
  existingFolderNames: string[];
  displayNames: ImportDisplayNames;
};

export type ParallelImportMatchRequest = ImportPlanBase & {
  mode: "parallel";
  sourceFilename: string;
  sourceWidth: number;
  sourceHeight: number;
  sourceLastFrame: number;
};

export type SeparateImportMatchRequest = ImportPlanBase & {
  mode: "separate";
  overheadFilename: string;
  sideFilename: string;
  overheadWidth: number;
  overheadHeight: number;
  sideWidth: number;
  sideHeight: number;
  overheadLastFrame: number;
  sideLastFrame: number;
};

export type ImportMatchRequest =
  | ParallelImportMatchRequest
  | SeparateImportMatchRequest;

export type ImportMatchPlan =
  | {
      ok: true;
      folderName: string;
      record: MatchRecord;
      mode: "parallel" | "separate";
    }
  | { ok: false; reason: string };

function buildRecord(
  req: ImportMatchRequest,
  folderName: string,
  resolution: VideoResolution,
  fps: MatchFps,
  nameSourceFilename: string,
): MatchRecord {
  const folderFrames = matchFolderFrameRange(
    req.sourceStartFrame,
    req.sourceEndFrame,
  );
  return {
    marker: MATCH_MARKER_KIND,
    schemaVersion: 1,
    name: folderName,
    importedAtMs: req.importedAtMs,
    matchDateTime: parseMatchDateTimeFromOverheadFilename(nameSourceFilename),
    lastOpenedAtMs: null,
    fps,
    resolution,
    startFrame: folderFrames.startFrame,
    endFrame: folderFrames.endFrame,
    displayNames: normalizeImportDisplayNames(
      req.displayNames.left,
      req.displayNames.right,
    ),
    rallies: [],
    analysis: initialAnalysisAfterImport(),
  };
}

export function planImportMatch(req: ImportMatchRequest): ImportMatchPlan {
  const names = validateImportDisplayNames(
    req.displayNames.left,
    req.displayNames.right,
  );
  if (!names.ok) {
    return { ok: false, reason: names.reason };
  }

  if (req.mode === "parallel") {
    const validation = validateParallelImportSource({
      filename: req.sourceFilename,
      width: req.sourceWidth,
      height: req.sourceHeight,
      declaredFps: req.fps,
    });
    if (!validation.ok) {
      return { ok: false, reason: validation.reason };
    }
    if (
      !validateImportBounds(
        req.sourceStartFrame,
        req.sourceEndFrame,
        req.sourceLastFrame,
      )
    ) {
      return { ok: false, reason: "bounds-exceed-source" };
    }

    const baseName = matchFolderNameFromOverheadFilename(req.sourceFilename);
    const folderName = uniqueFolderName(baseName, req.existingFolderNames);
    const record = buildRecord(
      req,
      folderName,
      validation.resolution,
      req.fps,
      req.sourceFilename,
    );
    return { ok: true, folderName, record, mode: "parallel" };
  }

  const validation = validateImportVideos({
    overheadFilename: req.overheadFilename,
    sideFilename: req.sideFilename,
    overheadWidth: req.overheadWidth,
    overheadHeight: req.overheadHeight,
    sideWidth: req.sideWidth,
    sideHeight: req.sideHeight,
    declaredFps: req.fps,
  });
  if (!validation.ok) {
    return { ok: false, reason: validation.reason };
  }
  if (
    !validateSeparateImportBounds(
      req.sourceStartFrame,
      req.sourceEndFrame,
      req.overheadLastFrame,
      req.sideLastFrame,
    )
  ) {
    return { ok: false, reason: "separate-bounds-not-in-both" };
  }

  const baseName = matchFolderNameFromOverheadFilename(req.overheadFilename);
  const folderName = uniqueFolderName(baseName, req.existingFolderNames);
  const record = buildRecord(
    req,
    folderName,
    validation.resolution,
    validation.fps,
    req.overheadFilename,
  );
  return { ok: true, folderName, record, mode: "separate" };
}
