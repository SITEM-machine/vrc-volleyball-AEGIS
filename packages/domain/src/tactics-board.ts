import type { MasCell } from "./mas.js";
import type { Side } from "./rally.js";

/** 1フレーム分の作戦ボード描画用（位置取り結果。Phase 3 以降で埋める） */
export type TacticsPlayerMark = {
  playerId: string;
  side: Side;
  mas: MasCell | null;
  displayName: string;
};

export type TacticsBallMark = {
  mas: MasCell | null;
};

export type TacticsFrameOverlay = {
  players: TacticsPlayerMark[];
  ball: TacticsBallMark | null;
};

/** ADR 0122: シーク中フレームに対応する配置。無ければ点を出さない */
export function tacticsOverlayForFrame(
  frames: ReadonlyMap<number, TacticsFrameOverlay> | null | undefined,
  frame: number,
): TacticsFrameOverlay | null {
  if (!frames || frames.size === 0) return null;
  return frames.get(frame) ?? null;
}
