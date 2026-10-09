import { readdir, readFile, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import {
  MATCH_MARKER_FILENAME,
  OVERHEAD_VIDEO_FILENAME,
  SIDE_VIDEO_FILENAME,
  isMatchIncomplete,
  missingRequiredMatchFiles,
} from "@vrc-volleyball/domain";
import { isMatchRecord, type MatchRecord } from "./match-record.js";
import type { DiscoveredMatch } from "./discovered-match.js";

export type { DiscoveredMatch };

async function fileExists(filePath: string): Promise<boolean> {
  try {
    const s = await stat(filePath);
    return s.isFile();
  } catch {
    return false;
  }
}

/** ADR 0077, 0078, 0079 */
export async function discoverMatches(
  matchesParentDir: string,
): Promise<DiscoveredMatch[]> {
  let entries: string[] = [];
  try {
    entries = await readdir(matchesParentDir);
  } catch {
    return [];
  }

  const results: DiscoveredMatch[] = [];

  for (const entry of entries) {
    const folderPath = path.join(matchesParentDir, entry);
    try {
      const s = await stat(folderPath);
      if (!s.isDirectory()) continue;
    } catch {
      continue;
    }

    const markerPath = path.join(folderPath, MATCH_MARKER_FILENAME);
    const hasMarker = await fileExists(markerPath);
    if (!hasMarker) continue;

    const hasOverheadVideo = await fileExists(
      path.join(folderPath, OVERHEAD_VIDEO_FILENAME),
    );
    const hasSideVideo = await fileExists(
      path.join(folderPath, SIDE_VIDEO_FILENAME),
    );

    let record: MatchRecord | null = null;
    try {
      const raw = await readFile(markerPath, "utf8");
      const parsed: unknown = JSON.parse(raw);
      if (isMatchRecord(parsed)) record = parsed;
    } catch {
      record = null;
    }

    results.push({
      folderPath,
      folderName: entry,
      record,
      hasMarker,
      hasOverheadVideo,
      hasSideVideo,
    });
  }

  return results;
}

export function mapDiscoveryToCompleteness(d: DiscoveredMatch) {
  const missing = missingRequiredMatchFiles({
    hasMarker: d.hasMarker && d.record !== null,
    hasOverheadVideo: d.hasOverheadVideo,
    hasSideVideo: d.hasSideVideo,
  });
  return {
    incomplete: isMatchIncomplete({
      hasMarker: d.hasMarker && d.record !== null,
      hasOverheadVideo: d.hasOverheadVideo,
      hasSideVideo: d.hasSideVideo,
    }),
    missing,
  };
}

export async function writeMatchRecord(
  folderPath: string,
  record: MatchRecord,
): Promise<void> {
  const markerPath = path.join(folderPath, MATCH_MARKER_FILENAME);
  await writeFile(markerPath, JSON.stringify(record, null, 2), "utf8");
}
