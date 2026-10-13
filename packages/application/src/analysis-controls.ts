import {
  buildQueueFromEntries,
  mergeQueueIntoEntries,
  type MatchQueueEntry,
} from "@vrc-volleyball/domain";
import {
  restartPositioning,
  restartProposalOnly,
  resumeAnalysis,
  stopAnalysis,
} from "@vrc-volleyball/domain";
import type { PositioningStorePort } from "./positioning-port.js";

export async function stopMatchAnalysis(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  matchId: string,
): Promise<{ entries: MatchQueueEntry[]; activeMatchId: string | null }> {
  let queue = buildQueueFromEntries(entries, activeMatchId);
  queue = stopAnalysis(queue, matchId);
  return {
    entries: mergeQueueIntoEntries(entries, queue),
    activeMatchId: queue.activeMatchId,
  };
}

export async function resumeMatchAnalysis(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  matchId: string,
): Promise<{ entries: MatchQueueEntry[]; activeMatchId: string | null }> {
  let queue = buildQueueFromEntries(entries, activeMatchId);
  queue = resumeAnalysis(queue, matchId);
  return {
    entries: mergeQueueIntoEntries(entries, queue),
    activeMatchId: queue.activeMatchId,
  };
}

export async function restartMatchPositioning(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  matchId: string,
  store: PositioningStorePort,
): Promise<{ entries: MatchQueueEntry[]; activeMatchId: string | null }> {
  await store.clearPositioningData(matchId);
  let queue = buildQueueFromEntries(entries, activeMatchId);
  queue = restartPositioning(queue, matchId);
  const merged = mergeQueueIntoEntries(entries, queue).map((e) =>
    e.matchId === matchId
      ? {
          ...e,
          analysis: {
            ...e.analysis,
            positioningLastFrame: null,
            stageStartedAtMs: null,
          },
        }
      : e,
  );
  return { entries: merged, activeMatchId: queue.activeMatchId };
}

export async function restartMatchProposalOnly(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  matchId: string,
): Promise<{ entries: MatchQueueEntry[]; activeMatchId: string | null }> {
  let queue = buildQueueFromEntries(entries, activeMatchId);
  queue = restartProposalOnly(queue, matchId);
  return {
    entries: mergeQueueIntoEntries(entries, queue),
    activeMatchId: queue.activeMatchId,
  };
}
