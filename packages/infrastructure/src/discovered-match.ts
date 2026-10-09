import type { MatchRecord } from "./match-record.js";

export type DiscoveredMatch = {
  folderPath: string;
  folderName: string;
  record: MatchRecord | null;
  hasMarker: boolean;
  hasOverheadVideo: boolean;
  hasSideVideo: boolean;
};
