import type { MatchQueueEntry } from "@vrc-volleyball/domain";
import {
  enqueueImportedMatch,
  reconcileQueueOnLaunch,
  tickAnalysisWorker,
} from "@vrc-volleyball/domain";
import type { DiscoveredMatch } from "@vrc-volleyball/infrastructure";
import {
  analysisFromRecord,
  applyAnalysisToRecord,
  type MatchRecord,
} from "@vrc-volleyball/infrastructure";

export function entriesFromDiscovered(
  discovered: DiscoveredMatch[],
): MatchQueueEntry[] {
  return discovered
    .filter((d): d is DiscoveredMatch & { record: MatchRecord } => d.record !== null)
    .map((d) => ({
      matchId: d.folderPath,
      importedAtMs: d.record.importedAtMs,
      analysis: analysisFromRecord(d.record),
    }));
}

export function applyEntriesToRecords(
  discovered: DiscoveredMatch[],
  entries: MatchQueueEntry[],
): DiscoveredMatch[] {
  return discovered.map((d) => {
    if (!d.record) return d;
    const entry = entries.find((e) => e.matchId === d.folderPath);
    if (!entry) return d;
    return {
      ...d,
      record: applyAnalysisToRecord(d.record, entry.analysis),
    };
  });
}

export function launchAnalysisQueue(
  discovered: DiscoveredMatch[],
  activeMatchId: string | null,
  nowMs: number = Date.now(),
): {
  discovered: DiscoveredMatch[];
  activeMatchId: string | null;
} {
  const entries = entriesFromDiscovered(discovered);
  const result = reconcileQueueOnLaunch(entries, activeMatchId, nowMs);
  return {
    discovered: applyEntriesToRecords(discovered, result.entries),
    activeMatchId: result.activeMatchId,
  };
}

export function afterImportAnalysisQueue(
  discovered: DiscoveredMatch[],
  activeMatchId: string | null,
  newMatchId: string,
  importedAtMs: number,
): {
  discovered: DiscoveredMatch[];
  activeMatchId: string | null;
} {
  const entries = entriesFromDiscovered(discovered);
  const result = enqueueImportedMatch(
    entries,
    activeMatchId,
    newMatchId,
    importedAtMs,
  );
  return {
    discovered: applyEntriesToRecords(discovered, result.entries),
    activeMatchId: result.activeMatchId,
  };
}

export function tickAnalysisQueue(
  discovered: DiscoveredMatch[],
  activeMatchId: string | null,
  nowMs: number,
  positioningStubMs = 3_000,
  proposalStubMs = 3_000,
): {
  discovered: DiscoveredMatch[];
  activeMatchId: string | null;
} {
  const entries = entriesFromDiscovered(discovered);
  const result = tickAnalysisWorker(
    entries,
    activeMatchId,
    nowMs,
    positioningStubMs,
    proposalStubMs,
  );
  return {
    discovered: applyEntriesToRecords(discovered, result.entries),
    activeMatchId: result.activeMatchId,
  };
}

/** ADR 0097: 終了時に running を interrupted として match.json に残す */
export function persistAnalysisOnAppExit(
  discovered: DiscoveredMatch[],
): DiscoveredMatch[] {
  return discovered.map((d) => {
    if (!d.record) return d;
    const a = d.record.analysis;
    const wasRunning =
      a.positioning === "running" || a.proposal === "running";
    if (!wasRunning || a.stoppedByUser) return d;

    return {
      ...d,
      record: applyAnalysisToRecord(d.record, {
        ...a,
        positioning: a.positioning === "running" ? "stopped" : a.positioning,
        proposal: a.proposal === "running" ? "stopped" : a.proposal,
        interruptedOnExit: true,
        stageStartedAtMs: null,
      }),
    };
  });
}
