import type { StoredPositioningFrame } from "@vrc-volleyball/domain";
import type { PositioningCheckpoint } from "./contract.js";

export type PositioningStorePort = {
  readCheckpoint(folderPath: string): Promise<PositioningCheckpoint | null>;
  writeCheckpoint(
    folderPath: string,
    checkpoint: PositioningCheckpoint,
  ): Promise<void>;
  appendFrames(
    folderPath: string,
    frames: StoredPositioningFrame[],
  ): Promise<void>;
  clearPositioningData(folderPath: string): Promise<void>;
  readAllFrames(folderPath: string): Promise<StoredPositioningFrame[]>;
};
