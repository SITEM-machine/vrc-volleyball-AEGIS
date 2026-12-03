import {
  completeProposalStage,
  ralliesFromScoreReads,
  type MatchQueueEntry,
  type ScoreRead,
} from "@vrc-volleyball/domain";
import type { MatchRecord } from "@vrc-volleyball/infrastructure";
import { proposeRalliesFromPositioning } from "@vrc-volleyball/proposal";
import type { PositioningStorePort } from "./positioning-port.js";

export type ProposalTickOutcome = {
  entries: MatchQueueEntry[];
  activeMatchId: string | null;
  recordPatch: Pick<MatchRecord, "rallies" | "analysis"> | null;
};

/** 提案 running の試合を一括処理（規則エンジン + 将来 AI 差し替え口） */
export async function tickProposalIfRunning(
  entries: MatchQueueEntry[],
  activeMatchId: string | null,
  record: MatchRecord,
  folderPath: string,
  store: PositioningStorePort,
  nowMs: number,
  scoreReads?: ScoreRead[] | null,
): Promise<ProposalTickOutcome> {
  const entry = entries.find((e) => e.matchId === folderPath);
  if (!entry || entry.analysis.proposal !== "running") {
    return { entries, activeMatchId, recordPatch: null };
  }

  // ADR 0175–0183: スコア表示から得点が取れたらそれを使い、取れなければ位置取りの規則へ戻る
  const fromScoreboard = scoreReads ? ralliesFromScoreReads(scoreReads) : [];
  const rallies =
    fromScoreboard.length > 0
      ? fromScoreboard
      : await proposeRalliesFromPositioning({
          frames: await store.readAllFrames(folderPath),
          resolution: record.resolution,
          startFrame: record.startFrame,
          endFrame: record.endFrame,
          displayNames: record.displayNames,
        });

  const completed = completeProposalStage(
    entries,
    activeMatchId,
    folderPath,
    nowMs,
  );
  const patched = completed.entries.find((e) => e.matchId === folderPath);

  return {
    entries: completed.entries,
    activeMatchId: completed.activeMatchId,
    recordPatch: patched
      ? {
          rallies,
          analysis: patched.analysis,
        }
      : { rallies, analysis: entry.analysis },
  };
}
