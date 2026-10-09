import type { WallClockDateTime } from "./match-datetime.js";

export type MatchListSortKey =
  | "importOrder"
  | "matchDateTime"
  | "name"
  | "lastOpened";

export type MatchListSortEntry = {
  id: string;
  name: string;
  importedAtMs: number;
  matchDateTime: WallClockDateTime | null;
  lastOpenedAtMs: number | null;
};

function wallClockToSortKey(dt: WallClockDateTime): number {
  return (
    dt.year * 1_000_000_000_000 +
    dt.month * 10_000_000_000 +
    dt.day * 100_000_000 +
    dt.hour * 1_000_000 +
    dt.minute * 10_000
  );
}

function compareNameAsc(a: string, b: string): number {
  return a.localeCompare(b, "ja", { sensitivity: "base" });
}

/** ADR 0067, 0068, 0069, 0070, 0071 */
export function sortMatchList(
  entries: MatchListSortEntry[],
  sortKey: MatchListSortKey,
): MatchListSortEntry[] {
  const copy = [...entries];

  copy.sort((a, b) => {
    switch (sortKey) {
      case "importOrder":
        return b.importedAtMs - a.importedAtMs;
      case "matchDateTime": {
        const aKey = a.matchDateTime
          ? wallClockToSortKey(a.matchDateTime)
          : -1;
        const bKey = b.matchDateTime
          ? wallClockToSortKey(b.matchDateTime)
          : -1;
        if (aKey === bKey) return b.importedAtMs - a.importedAtMs;
        return bKey - aKey;
      }
      case "name": {
        const byName = compareNameAsc(a.name, b.name);
        if (byName !== 0) return byName;
        return b.importedAtMs - a.importedAtMs;
      }
      case "lastOpened": {
        const aOpened = a.lastOpenedAtMs ?? -1;
        const bOpened = b.lastOpenedAtMs ?? -1;
        if (aOpened === bOpened) return b.importedAtMs - a.importedAtMs;
        return bOpened - aOpened;
      }
      default:
        return 0;
    }
  });

  return copy;
}
