import {
  completePositioningStage,
  type MatchQueueEntry,
} from "@vrc-volleyball/domain";
import type { MatchRecord } from "@vrc-volleyball/infrastructure";
import { runPositioningBatch } from "@vrc-volleyball/positioning";
import type { PositioningStorePort } from "./positioning-port.js";

export type PositioningTickOutcome = {
  entries: MatchQueueEntry[];
  activeMatchId: string | null;
  recordPatch: Partial<MatchRecord["analysis"]> | null;
};

/** 実行中試合の位置取りを1 tick 進める。提案スタブは別途 tickAnalysisWorker */
export async function tickPositioningIfRunning(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  record: MatchRecord,
  folderPath: string,
  store: PositioningStorePort,
  nowMs: number,
): Promise<PositioningTickOutcome> {
  const entry = entries.find((e) => e.matchId === folderPath);
  if (!entry || entry.analysis.positioning !== "running") {
    return { entries, activeMatchId, recordPatch: null };
  }

  const checkpoint = await store.readCheckpoint(folderPath);
  const batch = runPositioningBatch({
    checkpoint,
    startFrame: record.startFrame,
    endFrame: record.endFrame,
    resolution: record.resolution,
  });

  if (batch.appendedFrames.length > 0) {
    await store.appendFrames(folderPath, batch.appendedFrames);
  }
  await store.writeCheckpoint(folderPath, batch.checkpoint);

  const positioningLastFrame =
    batch.lastCompletedFrame ?? entry.analysis.positioningLastFrame;

  let nextEntries = entries.map((e) =>
    e.matchId === folderPath
      ? {
          ...e,
          analysis: {
            ...e.analysis,
            positioningLastFrame,
          },
        }
      : e,
  );

  if (!batch.complete) {
    return {
      entries: nextEntries,
      activeMatchId,
      recordPatch: { positioningLastFrame },
    };
  }

  const completed = completePositioningStage(
    nextEntries,
    activeMatchId,
    folderPath,
    nowMs,
  );
  const patched = completed.entries.find((e) => e.matchId === folderPath);
  return {
    entries: completed.entries,
    activeMatchId: completed.activeMatchId,
    recordPatch: patched?.analysis ?? null,
  };
}
