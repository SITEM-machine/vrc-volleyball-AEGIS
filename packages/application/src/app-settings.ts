import type { MatchListSortKey } from "@vrc-volleyball/domain";

export type AppSettings = {
  matchListSort: MatchListSortKey;
  lastOpenedByMatchId: Record<string, number>;
};

export const DEFAULT_APP_SETTINGS: AppSettings = {
  matchListSort: "importOrder",
  lastOpenedByMatchId: {},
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
