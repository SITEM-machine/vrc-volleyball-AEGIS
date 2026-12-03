import { invoke } from "@tauri-apps/api/core";
import { join } from "@tauri-apps/api/path";
import {
  afterImportAnalysisQueue,
  applyEntriesToRecords,
  entriesFromDiscovered,
  launchAnalysisQueue,
  persistAnalysisOnAppExit,
  readScoreTimeline,
  tickAnalysisQueue,
  type AppSettings,
} from "@vrc-volleyball/application";
import { SIDE_VIDEO_FILENAME, type VideoResolution } from "@vrc-volleyball/domain";
import {
  restartMatchPositioning,
  restartMatchProposalOnly,
  resumeMatchAnalysis,
  stopMatchAnalysis,
} from "@vrc-volleyball/application";
import type { DiscoveredMatch } from "@vrc-volleyball/infrastructure/discovered-match";
import { persistDiscoveredRecords } from "./matchStore";
import { createTauriPositioningStore } from "./positioningFileStore";
import { saveAppSettings } from "./settingsStore";

const positioningStore = createTauriPositioningStore();

function decodeBase64(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function readMatchScoreboard(
  folderPath: string,
  fps: number,
  resolution: VideoResolution,
): Promise<ReturnType<typeof readScoreTimeline> | null> {
  try {
    const side = await join(folderPath, SIDE_VIDEO_FILENAME);
    const b64 = await invoke<string>("extract_scoreboard_crops_b64", {
      path: side,
      scale: resolution === "4k" ? 2 : 1,
    });
    return readScoreTimeline(decodeBase64(b64), 200, 32, fps);
  } catch {
    return null;
  }
}

export async function bootstrapAnalysisQueue(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
): Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }> {
  const launched = launchAnalysisQueue(
    discovered,
    settings.analysisActiveMatchId,
  );
  await persistDiscoveredRecords(launched.discovered);
  const nextSettings = {
    ...settings,
    analysisActiveMatchId: launched.activeMatchId,
  };
  await saveAppSettings(nextSettings);
  return { discovered: launched.discovered, settings: nextSettings };
}

export async function completeImportAnalysisQueue(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
  newMatchId: string,
  importedAtMs: number,
): Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }> {
  const queued = afterImportAnalysisQueue(
    discovered,
    settings.analysisActiveMatchId,
    newMatchId,
    importedAtMs,
  );
  await persistDiscoveredRecords(queued.discovered);
  const nextSettings = {
    ...settings,
    analysisActiveMatchId: queued.activeMatchId,
  };
  await saveAppSettings(nextSettings);
  return { discovered: queued.discovered, settings: nextSettings };
}

export async function runAnalysisTick(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
): Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }> {
  const ticked = await tickAnalysisQueue(
    discovered,
    settings.analysisActiveMatchId,
    positioningStore,
    Date.now(),
    readMatchScoreboard,
  );
  await persistDiscoveredRecords(ticked.discovered);
  const nextSettings = {
    ...settings,
    analysisActiveMatchId: ticked.activeMatchId,
  };
  await saveAppSettings(nextSettings);
  return { discovered: ticked.discovered, settings: nextSettings };
}

export async function shutdownAnalysisQueue(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
): Promise<void> {
  const exited = persistAnalysisOnAppExit(discovered);
  await persistDiscoveredRecords(exited);
  await saveAppSettings({ ...settings, analysisActiveMatchId: null });
}

async function persistQueueChange(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
  entries: ReturnType<typeof entriesFromDiscovered>,
  activeMatchId: string | null,
): Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }> {
  const nextDiscovered = applyEntriesToRecords(discovered, entries);
  await persistDiscoveredRecords(nextDiscovered);
  const nextSettings = { ...settings, analysisActiveMatchId: activeMatchId };
  await saveAppSettings(nextSettings);
  return { discovered: nextDiscovered, settings: nextSettings };
}

export async function stopAnalysisForMatch(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
  matchId: string,
): Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }> {
  const entries = entriesFromDiscovered(discovered);
  const result = await stopMatchAnalysis(
    entries,
    settings.analysisActiveMatchId,
    matchId,
  );
  return persistQueueChange(
    discovered,
    settings,
    result.entries,
    result.activeMatchId,
  );
}

export async function resumeAnalysisForMatch(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
  matchId: string,
): Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }> {
  const entries = entriesFromDiscovered(discovered);
  const result = await resumeMatchAnalysis(
    entries,
    settings.analysisActiveMatchId,
    matchId,
  );
  return persistQueueChange(
    discovered,
    settings,
    result.entries,
    result.activeMatchId,
  );
}

export async function restartPositioningForMatch(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
  matchId: string,
): Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }> {
  const entries = entriesFromDiscovered(discovered);
  const result = await restartMatchPositioning(
    entries,
    settings.analysisActiveMatchId,
    matchId,
    positioningStore,
  );
  const cleared = discovered.map((d) =>
    d.folderPath === matchId && d.record
      ? { ...d, record: { ...d.record, rallies: [] } }
      : d,
  );
  return persistQueueChange(
    cleared,
    settings,
    result.entries,
    result.activeMatchId,
  );
}

export async function restartProposalForMatch(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
  matchId: string,
): Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }> {
  const entries = entriesFromDiscovered(discovered);
  const result = await restartMatchProposalOnly(
    entries,
    settings.analysisActiveMatchId,
    matchId,
  );
  const cleared = discovered.map((d) =>
    d.folderPath === matchId && d.record
      ? { ...d, record: { ...d.record, rallies: [] } }
      : d,
  );
  return persistQueueChange(
    cleared,
    settings,
    result.entries,
    result.activeMatchId,
  );
}

export { positioningStore };
