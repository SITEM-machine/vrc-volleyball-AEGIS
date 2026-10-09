import {
  MATCH_MARKER_FILENAME,
  OVERHEAD_VIDEO_FILENAME,
  SIDE_VIDEO_FILENAME,
} from "@vrc-volleyball/domain";
import type { DiscoveredMatch } from "@vrc-volleyball/infrastructure/discovered-match";
import { isMatchRecord } from "@vrc-volleyball/infrastructure/match-record";
import { readDir, readTextFile, stat } from "@tauri-apps/plugin-fs";
import { join } from "@tauri-apps/api/path";

async function isFile(path: string): Promise<boolean> {
  try {
    const info = await stat(path);
    return info.isFile;
  } catch {
    return false;
  }
}

export async function discoverMatchesTauri(
  matchesParentDir: string,
): Promise<DiscoveredMatch[]> {
  let entries: { name: string; isDirectory: boolean }[] = [];
  try {
    entries = await readDir(matchesParentDir);
  } catch {
    return [];
  }

  const results: DiscoveredMatch[] = [];

  for (const entry of entries) {
    if (!entry.isDirectory) continue;
    const folderPath = await join(matchesParentDir, entry.name);
    const markerPath = await join(folderPath, MATCH_MARKER_FILENAME);
    const hasMarker = await isFile(markerPath);
    if (!hasMarker) continue;

    const hasOverheadVideo = await isFile(
      await join(folderPath, OVERHEAD_VIDEO_FILENAME),
    );
    const hasSideVideo = await isFile(
      await join(folderPath, SIDE_VIDEO_FILENAME),
    );

    let record = null;
    try {
      const raw = await readTextFile(markerPath);
      const parsed: unknown = JSON.parse(raw);
      if (isMatchRecord(parsed)) record = parsed;
    } catch {
      record = null;
    }

    results.push({
      folderPath,
      folderName: entry.name,
      record,
      hasMarker,
      hasOverheadVideo,
      hasSideVideo,
    });
  }

  return results;
}
