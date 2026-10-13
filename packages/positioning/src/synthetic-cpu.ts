import {
  applyOccludedHeightRules,
  heightPxFromSidePoint,
  sideLayoutRefs,
  type HeadSample,
  type Side,
  type StoredPositioningFrame,
  type VideoResolution,
} from "@vrc-volleyball/domain";

/** 本物の検出モデル差し替え前の CPU 経路（0141）。フレーム番号から決定的に点を置く。 */
export function syntheticPositioningFrame(
  frame: number,
  resolution: VideoResolution,
): StoredPositioningFrame {
  const refs = sideLayoutRefs(resolution);
  const courtCenterX = resolution === "fhd" ? 960 : 1920;
  const courtCenterY = resolution === "fhd" ? 535 : 1070;

  const slots: Array<{ side: Side; trackIndex: number; u: number; v: number }> = [
    { side: "left", trackIndex: 0, u: 0.25, v: 0.35 },
    { side: "left", trackIndex: 1, u: 0.75, v: 0.35 },
    { side: "left", trackIndex: 2, u: 0.25, v: 0.65 },
    { side: "left", trackIndex: 3, u: 0.75, v: 0.65 },
    { side: "right", trackIndex: 0, u: 0.25, v: 0.35 },
    { side: "right", trackIndex: 1, u: 0.75, v: 0.35 },
    { side: "right", trackIndex: 2, u: 0.25, v: 0.65 },
    { side: "right", trackIndex: 3, u: 0.75, v: 0.65 },
  ];

  const phase = frame / 30;
  const rawHeads: HeadSample[] = slots.map((slot) => {
    const sideOffset = slot.side === "left" ? -420 : 420;
    const wobbleX = Math.sin(phase + slot.trackIndex) * 25;
    const wobbleY = Math.cos(phase * 0.7 + slot.u * 4) * 18;
    const overhead = {
      x: courtCenterX + sideOffset + (slot.u - 0.5) * 600 + wobbleX,
      y: courtCenterY + (slot.v - 0.5) * 400 + wobbleY,
    };
    const jump = Math.max(0, Math.sin(phase * 2 + slot.trackIndex) * 40);
    const floorY = refs.floorYAtNet - jump;
    const sideView = {
      x: refs.netX + (slot.side === "left" ? -180 : 180) + slot.u * 120,
      y: floorY,
    };
    const heightPx = heightPxFromSidePoint(refs, sideView);
    const hideSide =
      slot.side === "left" &&
      slot.trackIndex === 2 &&
      Math.floor(frame / 45) % 2 === 1;

    return {
      trackIndex: slot.trackIndex,
      side: slot.side,
      overhead,
      sideView: hideSide ? null : sideView,
      heightPx: hideSide ? null : heightPx,
      occludedOnSide: hideSide,
    };
  });

  const heads = applyOccludedHeightRules(rawHeads, refs);

  const ballOverhead = {
    x: courtCenterX + Math.sin(phase * 1.3) * 500,
    y: courtCenterY - 80 + Math.cos(phase) * 60,
  };
  const ballSide = {
    x: refs.netX + Math.sin(phase * 1.3) * 200,
    y: refs.floorYAtNet - 120 - Math.abs(Math.sin(phase * 2)) * 80,
  };

  return {
    frame,
    heads: heads.map((h) => ({
      trackIndex: h.trackIndex,
      side: h.side,
      overhead: h.overhead,
      sideView: h.sideView,
      heightPx: h.heightPx,
      occludedOnSide: h.occludedOnSide,
    })),
    ball: {
      overhead: ballOverhead,
      sideView: ballSide,
      heightPx: heightPxFromSidePoint(refs, ballSide),
    },
  };
}
