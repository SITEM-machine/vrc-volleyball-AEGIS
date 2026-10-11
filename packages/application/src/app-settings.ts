import type { MatchListSortKey } from "@vrc-volleyball/domain";

export type AppSettings = {
  matchListSort: MatchListSortKey;
  lastOpenedByMatchId: Record<string, number>;
  /** 0098: キューの実行中試合（match フォルダパス） */
  analysisActiveMatchId: string | null;
};

export const DEFAULT_APP_SETTINGS: AppSettings = {
  matchListSort: "importOrder",
  lastOpenedByMatchId: {},
  analysisActiveMatchId: null,
};

/** ADR 0080, 0081, 0072 */
export function recordMatchOpened(
  settings: AppSettings,
  matchId: string,
  openedAtMs: number,
): AppSettings {
  return {
    ...settings,
    lastOpenedByMatchId: {
      ...settings.lastOpenedByMatchId,
      [matchId]: openedAtMs,
    },
  };
}

export function clearPreferencesOnUninstallKeepMatches(): AppSettings {
  return { ...DEFAULT_APP_SETTINGS };
}
