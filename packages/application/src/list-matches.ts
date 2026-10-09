import {
  buildMatchListRowView,
  matchListAnalysisLabel,
  sortMatchList,
  type MatchListSortKey,
} from "@vrc-volleyball/domain";
import {
  mapDiscoveryToCompleteness,
  type DiscoveredMatch,
} from "@vrc-volleyball/infrastructure";
import type { AppSettings } from "./app-settings.js";

export type MatchListItem = {
  id: string;
  folderPath: string;
  row: ReturnType<typeof buildMatchListRowView>;
};

export function buildMatchListFromDiscovered(
  discovered: DiscoveredMatch[],
  settings: AppSettings,
): MatchListItem[] {
  const sortKey: MatchListSortKey = settings.matchListSort;

  const entries = discovered.map((d) => toSortEntry(d, settings));
  const sorted = sortMatchList(entries, sortKey);

  return sorted.map((entry) => {
    const d = discovered.find((x) => x.folderPath === entry.id)!;
    const { incomplete } = mapDiscoveryToCompleteness(d);
    const record = d.record;
    const analysisState = record
      ? {
          matchId: d.folderPath,
          importedAtMs: record.importedAtMs,
          positioning: record.analysis.positioning,
          proposal: record.analysis.proposal,
          stoppedByUser: record.analysis.stoppedByUser,
          interruptedOnExit: record.analysis.interruptedOnExit,
        }
      : null;

    return {
      id: d.folderPath,
      folderPath: d.folderPath,
      row: buildMatchListRowView({
        name: record?.name ?? d.folderName,
        matchDateTime: record?.matchDateTime ?? null,
        incomplete,
        analysisLabel: analysisState
          ? matchListAnalysisLabel(analysisState)
          : null,
      }),
    };
  });
}

function toSortEntry(d: DiscoveredMatch, settings: AppSettings) {
  const record = d.record;
  return {
    id: d.folderPath,
    name: record?.name ?? d.folderName,
    importedAtMs: record?.importedAtMs ?? 0,
    matchDateTime: record?.matchDateTime ?? null,
    lastOpenedAtMs: settings.lastOpenedByMatchId[d.folderPath] ?? null,
  };
}
