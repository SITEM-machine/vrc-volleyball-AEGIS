import type { AnalysisQueueState, MatchAnalysisState } from "./analysis-queue.js";
import {
  onAppLaunch,
  onImportComplete,
  onPositioningComplete,
  onProposalComplete,
  startNextIfPossible,
} from "./analysis-queue.js";

export type PersistedAnalysis = {
  positioning: MatchAnalysisState["positioning"];
  proposal: MatchAnalysisState["proposal"];
  stoppedByUser: boolean;
  interruptedOnExit: boolean;
  stageStartedAtMs: number | null;
  /** 位置取りで最後に書き込んだフレーム（match.json 上の進捗。ADR 0093） */
  positioningLastFrame: number | null;
};

export type MatchQueueEntry = {
  matchId: string;
  importedAtMs: number;
  analysis: PersistedAnalysis;
};

export function buildQueueFromEntries(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
): AnalysisQueueState {
  return {
    activeMatchId,
    matches: entries.map((e) => ({
      matchId: e.matchId,
      importedAtMs: e.importedAtMs,
      positioning: e.analysis.positioning,
      proposal: e.analysis.proposal,
      stoppedByUser: e.analysis.stoppedByUser,
      interruptedOnExit: e.analysis.interruptedOnExit,
    })),
  };
}

export function mergeQueueIntoEntries(
  entries: MatchQueueEntry[],
  queue: AnalysisQueueState,
): MatchQueueEntry[] {
  return entries.map((entry) => {
    const m = queue.matches.find((x) => x.matchId === entry.matchId);
    if (!m) return entry;
    return {
      ...entry,
      analysis: {
        ...entry.analysis,
        positioning: m.positioning,
        proposal: m.proposal,
        stoppedByUser: m.stoppedByUser,
        interruptedOnExit: m.interruptedOnExit,
      },
    };
  });
}

export function initialAnalysisAfterImport(): PersistedAnalysis {
  return {
    positioning: "waiting",
    proposal: "idle",
    stoppedByUser: false,
    interruptedOnExit: false,
    stageStartedAtMs: null,
    positioningLastFrame: null,
  };
}

export function markStageStarted(
  analysis: PersistedAnalysis,
  nowMs: number,
): PersistedAnalysis {
  return { ...analysis, stageStartedAtMs: nowMs };
}

export function clearStageStarted(
  analysis: PersistedAnalysis,
): PersistedAnalysis {
  return { ...analysis, stageStartedAtMs: null };
}

function withStageStartedOnActive(
  entries: MatchQueueEntry[],
  queue: AnalysisQueueState,
  nowMs: number,
): MatchQueueEntry[] {
  if (!queue.activeMatchId) return entries;
  const active = queue.matches.find((m) => m.matchId === queue.activeMatchId);
  if (!active) return entries;
  if (active.positioning !== "running" && active.proposal !== "running") {
    return entries;
  }
  return entries.map((e) => {
    if (e.matchId !== queue.activeMatchId) return e;
    if (e.analysis.stageStartedAtMs != null) return e;
    return { ...e, analysis: markStageStarted(e.analysis, nowMs) };
  });
}

function finalize(
  entries: MatchQueueEntry[],
  queue: AnalysisQueueState,
  nowMs: number,
): { entries: MatchQueueEntry[]; activeMatchId: string | null } {
  const merged = mergeQueueIntoEntries(entries, queue);
  return {
    entries: withStageStartedOnActive(merged, queue, nowMs),
    activeMatchId: queue.activeMatchId,
  };
}

/** 起動時: 中断の自動再開 + 次を走らせる（0097, 0087） */
export function reconcileQueueOnLaunch(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  nowMs: number = Date.now(),
): { entries: MatchQueueEntry[]; activeMatchId: string | null } {
  let queue = buildQueueFromEntries(entries, activeMatchId);
  queue = onAppLaunch(queue);
  queue = startNextIfPossible(queue);
  return finalize(entries, queue, nowMs);
}

export function enqueueImportedMatch(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  matchId: string,
  importedAtMs: number,
): { entries: MatchQueueEntry[]; activeMatchId: string | null } {
  const exists = entries.some((e) => e.matchId === matchId);
  const nextEntries: MatchQueueEntry[] = exists
    ? entries
    : [
        ...entries,
        {
          matchId,
          importedAtMs,
          analysis: initialAnalysisAfterImport(),
        },
      ];
  let queue = buildQueueFromEntries(nextEntries, activeMatchId);
  queue = onImportComplete(queue, matchId, importedAtMs);
  return finalize(nextEntries, queue, importedAtMs);
}

/** 位置取り完了をキューへ反映（worker がフレーム処理を終えたあと） */
export function completePositioningStage(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  matchId: string,
  nowMs: number,
): { entries: MatchQueueEntry[]; activeMatchId: string | null } {
  let queue = buildQueueFromEntries(entries, activeMatchId);
  queue = onPositioningComplete(queue, matchId);
  let updated = mergeQueueIntoEntries(entries, queue).map((e) =>
    e.matchId === matchId
      ? { ...e, analysis: clearStageStarted(e.analysis) }
      : e,
  );
  queue = buildQueueFromEntries(updated, queue.activeMatchId);
  queue = startNextIfPossible(queue);
  return finalize(updated, queue, nowMs);
}

export function completeProposalStage(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  matchId: string,
  nowMs: number,
): { entries: MatchQueueEntry[]; activeMatchId: string | null } {
  let queue = buildQueueFromEntries(entries, activeMatchId);
  queue = onProposalComplete(queue, matchId);
  let updated = mergeQueueIntoEntries(entries, queue).map((e) =>
    e.matchId === matchId
      ? { ...e, analysis: clearStageStarted(e.analysis) }
      : e,
  );
  queue = buildQueueFromEntries(updated, queue.activeMatchId);
  queue = startNextIfPossible(queue);
  return finalize(updated, queue, nowMs);
}

export function tickAnalysisWorker(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  nowMs: number,
): { entries: MatchQueueEntry[]; activeMatchId: string | null } {
  let queue = buildQueueFromEntries(entries, activeMatchId);
  if (!queue.activeMatchId) {
    queue = startNextIfPossible(queue);
    return finalize(entries, queue, nowMs);
  }

  const matchId = queue.activeMatchId;
  const entry = entries.find((e) => e.matchId === matchId);
  const active = queue.matches.find((m) => m.matchId === matchId);
  if (!entry || !active) {
    return { entries, activeMatchId };
  }

  const merged = mergeQueueIntoEntries(entries, queue);
  const withStage = withStageStartedOnActive(merged, queue, nowMs);
  const started =
    withStage.find((e) => e.matchId === matchId)?.analysis.stageStartedAtMs ??
    null;

  if (started == null) {
    return { entries: withStage, activeMatchId: queue.activeMatchId };
  }

  if (active.positioning === "running" || active.proposal === "running") {
    return { entries: withStage, activeMatchId: queue.activeMatchId };
  }

  return { entries: withStage, activeMatchId: queue.activeMatchId };
}
