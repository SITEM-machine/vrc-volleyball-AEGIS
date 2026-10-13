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
import type { PositioningStorePort } from "./positioning-port.js";
import { tickPositioningIfRunning } from "./positioning-tick.js";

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

const PROPOSAL_STUB_MS = 3_000;

function patchDiscoveredAnalysis(
  discovered: DiscoveredMatch[],
  matchId: string,
  analysis: MatchRecord["analysis"],
): DiscoveredMatch[] {
  return discovered.map((d) => {
    if (d.folderPath !== matchId || !d.record) return d;
    return { ...d, record: applyAnalysisToRecord(d.record, analysis) };
  });
}

export async function tickAnalysisQueue(
  discovered: DiscoveredMatch[],
  activeMatchId: string | null,
  store: PositioningStorePort,
  nowMs: number = Date.now(),
  proposalStubMs: number = PROPOSAL_STUB_MS,
): Promise<{
  discovered: DiscoveredMatch[];
  activeMatchId: string | null;
}> {
  let entries = entriesFromDiscovered(discovered);
  let nextDiscovered = discovered;

  const stagePrep = tickAnalysisWorker(
    entries,
    activeMatchId,
    nowMs,
    proposalStubMs,
  );
  entries = stagePrep.entries;
  activeMatchId = stagePrep.activeMatchId;

  if (activeMatchId) {
    const target = nextDiscovered.find(
      (d): d is DiscoveredMatch & { record: MatchRecord } =>
        d.folderPath === activeMatchId && d.record !== null,
    );
    if (target?.record.analysis.positioning === "running") {
      const pos = await tickPositioningIfRunning(
        entries,
        activeMatchId,
        target.record,
        activeMatchId,
        store,
        nowMs,
      );
      entries = pos.entries;
      activeMatchId = pos.activeMatchId;
      if (pos.recordPatch) {
        nextDiscovered = patchDiscoveredAnalysis(
          nextDiscovered,
          target.folderPath,
          { ...target.record.analysis, ...pos.recordPatch },
        );
      }
    }
  }

  const result = tickAnalysisWorker(
    entries,
    activeMatchId,
    nowMs,
    proposalStubMs,
  );
  return {
    discovered: applyEntriesToRecords(nextDiscovered, result.entries),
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
