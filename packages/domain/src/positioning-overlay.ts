import type { VideoResolution } from "./import-validation.js";
import { overheadPixelToMas } from "./mas.js";
import type { PixelPoint } from "./mas.js";
import type { Side } from "./rally.js";
import type { TacticsBallMark, TacticsFrameOverlay, TacticsPlayerMark } from "./tactics-board.js";
import type { HeadSample } from "./positioning-height.js";

export type StoredPositioningFrame = {
  frame: number;
  heads: Array<{
    trackIndex: number;
    side: Side;
    overhead: PixelPoint | null;
    sideView: PixelPoint | null;
    heightPx: number | null;
    occludedOnSide: boolean;
  }>;
  ball: {
    overhead: PixelPoint | null;
    sideView: PixelPoint | null;
    heightPx: number | null;
  } | null;
};

export function playerIdForTrack(side: Side, trackIndex: number): string {
  return `${side}-${trackIndex}`;
}

export function frameToTacticsOverlay(
  frame: StoredPositioningFrame,
  resolution: VideoResolution,
  displayNames: { left: string[]; right: string[] },
): TacticsFrameOverlay {
  const players: TacticsPlayerMark[] = frame.heads.map((h) => {
    const mas =
      h.overhead != null
        ? overheadPixelToMas(resolution, h.side, h.overhead)
        : null;
    const slot = h.trackIndex;
    const name =
      h.side === "left"
        ? (displayNames.left[slot] ?? "")
        : (displayNames.right[slot] ?? "");
    return {
      playerId: playerIdForTrack(h.side, h.trackIndex),
      side: h.side,
      mas,
      displayName: name,
    };
  });

  let ball: TacticsBallMark | null = null;
  if (frame.ball?.overhead) {
    const side: Side =
      frame.ball.overhead.x <
      (resolution === "fhd" ? 960 : 1920)
        ? "left"
        : "right";
    ball = {
      mas: overheadPixelToMas(resolution, side, frame.ball.overhead),
    };
  }

  return { players, ball };
}

export function buildOverlayMap(
  frames: StoredPositioningFrame[],
  resolution: VideoResolution,
  displayNames: { left: string[]; right: string[] },
): Map<number, TacticsFrameOverlay> {
  const map = new Map<number, TacticsFrameOverlay>();
  for (const f of frames) {
    map.set(f.frame, frameToTacticsOverlay(f, resolution, displayNames));
  }
  return map;
}

export function headSamplesFromStored(frame: StoredPositioningFrame): HeadSample[] {
  return frame.heads.map((h) => ({
    trackIndex: h.trackIndex,
    side: h.side,
    overhead: h.overhead,
    sideView: h.sideView,
    heightPx: h.heightPx,
    occludedOnSide: h.occludedOnSide,
  }));
}
