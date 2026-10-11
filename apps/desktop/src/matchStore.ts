import { MATCH_MARKER_FILENAME } from "@vrc-volleyball/domain";
import type { DiscoveredMatch } from "@vrc-volleyball/infrastructure/discovered-match";
import type { MatchRecord } from "@vrc-volleyball/infrastructure/match-record";
import { writeTextFile } from "@tauri-apps/plugin-fs";
import { join } from "@tauri-apps/api/path";

export async function writeMatchRecord(
  folderPath: string,
  record: MatchRecord,
): Promise<void> {
  const path = await join(folderPath, MATCH_MARKER_FILENAME);
  await writeTextFile(path, JSON.stringify(record, null, 2));
}

export async function persistDiscoveredRecords(
  discovered: DiscoveredMatch[],
): Promise<void> {
  await Promise.all(
    discovered
      .filter((d): d is DiscoveredMatch & { record: MatchRecord } => d.record !== null)
      .map((d) => writeMatchRecord(d.folderPath, d.record)),
  );
}
