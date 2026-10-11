import {
  afterImportAnalysisQueue,
  launchAnalysisQueue,
  persistAnalysisOnAppExit,
  tickAnalysisQueue,
  type AppSettings,
} from "@vrc-volleyball/application";
import type { DiscoveredMatch } from "@vrc-volleyball/infrastructure/discovered-match";
import { persistDiscoveredRecords } from "./matchStore";
import { saveAppSettings } from "./settingsStore";

const STUB_MS = 3_000;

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
  const ticked = tickAnalysisQueue(
    discovered,
    settings.analysisActiveMatchId,
    Date.now(),
    STUB_MS,
    STUB_MS,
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
