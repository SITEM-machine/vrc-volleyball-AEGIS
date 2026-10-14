import {
  afterImportAnalysisQueue,
  applyEntriesToRecords,
  entriesFromDiscovered,
  launchAnalysisQueue,
  persistAnalysisOnAppExit,
  tickAnalysisQueue,
  type AppSettings,
} from "@vrc-volleyball/application";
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
