export type StageStatus = "idle" | "waiting" | "running" | "stopped";

export type MatchAnalysisState = {
  matchId: string;
  importedAtMs: number;
  positioning: StageStatus;
  proposal: StageStatus;
  /** 人が止めた（ADR 0094: 自動再開しない） */
  stoppedByUser: boolean;
  /** 終了時に running だった（ADR 0097: 次回起動で自動再開） */
  interruptedOnExit: boolean;
};

export type AnalysisQueueState = {
  matches: MatchAnalysisState[];
  /** 現在走っている試合 ID（ADR 0090） */
  activeMatchId: string | null;
};

function findMatch(state: AnalysisQueueState, matchId: string) {
  return state.matches.find((m) => m.matchId === matchId);
}

function fifoOrder(matches: MatchAnalysisState[]): MatchAnalysisState[] {
  return [...matches].sort((a, b) => a.importedAtMs - b.importedAtMs);
}

function pickNextRunnable(
  state: AnalysisQueueState,
): MatchAnalysisState | null {
  const ordered = fifoOrder(state.matches);
  for (const m of ordered) {
    if (m.matchId === state.activeMatchId) continue;
    if (m.positioning === "waiting") return m;
    if (m.positioning === "idle" && m.proposal === "waiting") return m;
  }
  return null;
}

function promoteToFront(
  matches: MatchAnalysisState[],
  matchId: string,
): MatchAnalysisState[] {
  const target = matches.find((m) => m.matchId === matchId);
  if (!target) return matches;
  const rest = matches.filter((m) => m.matchId !== matchId);
  const minImport = Math.min(...matches.map((m) => m.importedAtMs));
  return [{ ...target, importedAtMs: minImport - 1 }, ...rest];
}

export function createQueueAfterImport(
  state: AnalysisQueueState,
  matchId: string,
  importedAtMs: number,
): AnalysisQueueState {
  const exists = state.matches.some((m) => m.matchId === matchId);
  const matches: MatchAnalysisState[] = exists
    ? state.matches.map((m) =>
        m.matchId === matchId
          ? {
              ...m,
              positioning: "waiting" as StageStatus,
              proposal: "idle" as StageStatus,
              stoppedByUser: false,
              interruptedOnExit: false,
            }
          : m,
      )
    : [
        ...state.matches,
        {
          matchId,
          importedAtMs,
          positioning: "waiting" as StageStatus,
          proposal: "idle" as StageStatus,
          stoppedByUser: false,
          interruptedOnExit: false,
        },
      ];

  let next: AnalysisQueueState = { ...state, matches };

  if (!next.activeMatchId) {
    next = startNextIfPossible(next);
  }

  return next;
}

export function startNextIfPossible(
  state: AnalysisQueueState,
): AnalysisQueueState {
  if (state.activeMatchId) return state;

  const nextMatch = pickNextRunnable(state);
  if (!nextMatch) return state;

  const matches = state.matches.map((m) => {
    if (m.matchId !== nextMatch.matchId) return m;
    if (m.positioning === "waiting") {
      return { ...m, positioning: "running" as StageStatus };
    }
    if (m.positioning === "idle" && m.proposal === "waiting") {
      return { ...m, proposal: "running" as StageStatus };
    }
    return m;
  });

  return { matches, activeMatchId: nextMatch.matchId };
}

/** ADR 0087: 取り込み後に位置取りが自動開始（キュー経由） */
export function onImportComplete(
  state: AnalysisQueueState,
  matchId: string,
  importedAtMs: number,
): AnalysisQueueState {
  return createQueueAfterImport(state, matchId, importedAtMs);
}

/** ADR 0088: 位置取り完了で提案を waiting へ（キューが走らせる） */
export function onPositioningComplete(
  state: AnalysisQueueState,
  matchId: string,
): AnalysisQueueState {
  const matches = state.matches.map((m) => {
    if (m.matchId !== matchId) return m;
    return {
      ...m,
      positioning: "idle" as StageStatus,
      proposal: "waiting" as StageStatus,
    };
  });

  let next: AnalysisQueueState = {
    matches,
    activeMatchId: null,
  };
  next = startNextIfPossible(next);
  return next;
}

/** 提案完了（一覧から解析ラベルが消える — ADR 0101） */
export function onProposalComplete(
  state: AnalysisQueueState,
  matchId: string,
): AnalysisQueueState {
  const matches = state.matches.map((m) => {
    if (m.matchId !== matchId) return m;
    return {
      ...m,
      proposal: "idle" as StageStatus,
    };
  });

  return {
    matches,
    activeMatchId: state.activeMatchId === matchId ? null : state.activeMatchId,
  };
}

/** ADR 0092, 0094 */
export function stopAnalysis(
  state: AnalysisQueueState,
  matchId: string,
): AnalysisQueueState {
  const m = findMatch(state, matchId);
  if (!m) return state;

  const matches = state.matches.map((entry) => {
    if (entry.matchId !== matchId) return entry;
    const positioning =
      entry.positioning === "running"
        ? ("stopped" as StageStatus)
        : entry.positioning;
    const proposal =
      entry.proposal === "running" ? ("stopped" as StageStatus) : entry.proposal;
    return {
      ...entry,
      positioning,
      proposal,
      stoppedByUser: true,
      interruptedOnExit: false,
    };
  });

  const activeMatchId =
    state.activeMatchId === matchId ? null : state.activeMatchId;

  let next: AnalysisQueueState = { matches, activeMatchId };
  if (!next.activeMatchId) {
    next = startNextIfPossible(next);
  }
  return next;
}

/** ADR 0094, 0096: 手動再開、待ちの先頭へ */
export function resumeAnalysis(
  state: AnalysisQueueState,
  matchId: string,
): AnalysisQueueState {
  let matches = state.matches.map((entry) => {
    if (entry.matchId !== matchId) return entry;
    const positioning =
      entry.positioning === "stopped" ? ("waiting" as StageStatus) : entry.positioning;
    const proposal =
      entry.proposal === "stopped" ? ("waiting" as StageStatus) : entry.proposal;
    return {
      ...entry,
      positioning,
      proposal,
      stoppedByUser: false,
    };
  });

  matches = promoteToFront(matches, matchId);

  let next: AnalysisQueueState = { ...state, matches };
  if (!next.activeMatchId) {
    next = startNextIfPossible(next);
  }
  return next;
}

/** ADR 0097: 起動時、中断のみ自動再開 */
export function onAppLaunch(
  state: AnalysisQueueState,
): AnalysisQueueState {
  const matches = state.matches.map((entry) => {
    if (!entry.interruptedOnExit || entry.stoppedByUser) return entry;

    const positioning =
      entry.positioning === "stopped" || entry.positioning === "running"
        ? ("waiting" as StageStatus)
        : entry.positioning;
    const proposal =
      entry.proposal === "stopped" || entry.proposal === "running"
        ? entry.positioning === "idle"
          ? ("waiting" as StageStatus)
          : entry.proposal
        : entry.proposal;

    return {
      ...entry,
      positioning,
      proposal,
      interruptedOnExit: false,
    };
  });

  let next: AnalysisQueueState = {
    matches,
    activeMatchId: null,
  };
  next = startNextIfPossible(next);
  return next;
}

/** アプリ終了時に running を interrupted に */
export function onAppExit(state: AnalysisQueueState): AnalysisQueueState {
  const matches = state.matches.map((entry) => {
    if (entry.stoppedByUser) return entry;

    const wasRunning =
      entry.positioning === "running" || entry.proposal === "running";
    if (!wasRunning) return entry;

    const positioning =
      entry.positioning === "running"
        ? ("stopped" as StageStatus)
        : entry.positioning;
    const proposal =
      entry.proposal === "running" ? ("stopped" as StageStatus) : entry.proposal;

    return {
      ...entry,
      positioning,
      proposal,
      interruptedOnExit: true,
    };
  });

  return {
    matches,
    activeMatchId: null,
  };
}

/** ADR 0104–0108: やり直しは待ち先頭 */
export function restartPositioning(
  state: AnalysisQueueState,
  matchId: string,
): AnalysisQueueState {
  let matches = state.matches.map((entry) => {
    if (entry.matchId !== matchId) return entry;
    return {
      ...entry,
      positioning: "waiting" as StageStatus,
      proposal: "idle" as StageStatus,
      stoppedByUser: false,
      interruptedOnExit: false,
    };
  });
  matches = promoteToFront(matches, matchId);

  let next: AnalysisQueueState = { ...state, matches };
  if (state.activeMatchId === matchId) {
    next = { ...next, activeMatchId: null };
  }
  if (!next.activeMatchId) {
    next = startNextIfPossible(next);
  }
  return next;
}

export function restartProposalOnly(
  state: AnalysisQueueState,
  matchId: string,
): AnalysisQueueState {
  let matches = state.matches.map((entry) => {
    if (entry.matchId !== matchId) return entry;
    return {
      ...entry,
      proposal: "waiting" as StageStatus,
      stoppedByUser: false,
      interruptedOnExit: false,
    };
  });
  matches = promoteToFront(matches, matchId);

  let next: AnalysisQueueState = { ...state, matches };
  if (state.activeMatchId === matchId) {
    next = { ...next, activeMatchId: null };
  }
  if (!next.activeMatchId) {
    next = startNextIfPossible(next);
  }
  return next;
}

export type MatchListAnalysisLabel =
  | null
  | "positioningRunning"
  | "positioningWaiting"
  | "positioningStopped"
  | "proposalRunning"
  | "proposalWaiting"
  | "proposalStopped";

/** ADR 0099, 0100–0103, 0101（完了印なし） */
export function matchListAnalysisLabel(
  state: MatchAnalysisState,
): MatchListAnalysisLabel {
  if (state.positioning === "running") return "positioningRunning";
  if (state.positioning === "waiting") return "positioningWaiting";
  if (state.positioning === "stopped") return "positioningStopped";

  if (state.proposal === "running") return "proposalRunning";
  if (state.proposal === "waiting") return "proposalWaiting";
  if (state.proposal === "stopped") return "proposalStopped";

  return null;
}

export const ANALYSIS_LABEL_JA: Record<
  Exclude<MatchListAnalysisLabel, null>,
  string
> = {
  positioningRunning: "位置取り中",
  positioningWaiting: "位置取り待ち",
  positioningStopped: "位置取り停止",
  proposalRunning: "提案中",
  proposalWaiting: "提案待ち",
  proposalStopped: "提案停止",
};
