/** 試合フォルダ直下。match.json とは別ファイルでチェックポイント（ADR 0093） */
export const POSITIONING_DIR_NAME = "positioning";
export const POSITIONING_CHECKPOINT_FILENAME = "checkpoint.json";
export const POSITIONING_FRAMES_FILENAME = "frames.jsonl";

export const POSITIONING_CHECKPOINT_MARKER = "positioning-checkpoint" as const;

export type PositioningCheckpoint = {
  marker: typeof POSITIONING_CHECKPOINT_MARKER;
  schemaVersion: 1;
  /** 次に処理するフレーム番号（試合フォルダ内の絶対フレーム） */
  nextFrame: number;
};

export function createInitialCheckpoint(startFrame: number): PositioningCheckpoint {
  return {
    marker: POSITIONING_CHECKPOINT_MARKER,
    schemaVersion: 1,
    nextFrame: startFrame,
  };
}

export function isPositioningCheckpoint(value: unknown): value is PositioningCheckpoint {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return (
    v.marker === POSITIONING_CHECKPOINT_MARKER &&
    v.schemaVersion === 1 &&
    typeof v.nextFrame === "number"
  );
}

/** 1 tick あたりに進めるフレーム数（CPU 経路。ADR 0141） */
export const FRAMES_PER_POSITIONING_TICK = 30;
