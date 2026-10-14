import {
  applyOccludedHeightRules,
  heightPxFromSidePoint,
  sideLayoutRefs,
  type HeadSample,
  type Side,
  type StoredPositioningFrame,
  type VideoResolution,
} from "@vrc-volleyball/domain";

const RALLY_CYCLE_FRAMES = 150;
const SERVE_FORMATION_FRAMES = 12;
const FLOOR_CONTACT_FRAME_IN_CYCLE = 80;

function scaleCoord(n: number, resolution: VideoResolution): number {
  return resolution === "fhd" ? n : n * 2;
}

function syntheticServeFormation(
  frame: number,
  resolution: VideoResolution,
  servingSide: Side,
): StoredPositioningFrame {
  const refs = sideLayoutRefs(resolution);
  const s = (n: number) => scaleCoord(n, resolution);

  const leftFull = [
    { trackIndex: 0, overhead: { x: s(520), y: s(400) } },
    { trackIndex: 1, overhead: { x: s(520), y: s(650) } },
    { trackIndex: 2, overhead: { x: s(700), y: s(400) } },
    { trackIndex: 3, overhead: { x: s(700), y: s(650) } },
  ];
  const leftServe = [
    { trackIndex: 0, overhead: null },
    { trackIndex: 1, overhead: { x: s(520), y: s(650) } },
    { trackIndex: 2, overhead: { x: s(700), y: s(400) } },
    { trackIndex: 3, overhead: { x: s(700), y: s(650) } },
  ];
  const rightFull = [
    { trackIndex: 0, overhead: { x: s(1220), y: s(400) } },
    { trackIndex: 1, overhead: { x: s(1220), y: s(650) } },
    { trackIndex: 2, overhead: { x: s(1400), y: s(400) } },
    { trackIndex: 3, overhead: { x: s(1400), y: s(650) } },
  ];
  const rightServe = [
    { trackIndex: 0, overhead: null },
    { trackIndex: 1, overhead: { x: s(1220), y: s(650) } },
    { trackIndex: 2, overhead: { x: s(1400), y: s(400) } },
    { trackIndex: 3, overhead: { x: s(1400), y: s(650) } },
  ];

  const left = servingSide === "left" ? leftServe : leftFull;
  const right = servingSide === "right" ? rightServe : rightFull;

  const heads: StoredPositioningFrame["heads"] = [
    ...left.map((p) => ({
      trackIndex: p.trackIndex,
      side: "left" as const,
      overhead: p.overhead,
      sideView: null,
      heightPx: null,
      occludedOnSide: false,
    })),
    ...right.map((p) => ({
      trackIndex: p.trackIndex,
      side: "right" as const,
      overhead: p.overhead,
      sideView: null,
      heightPx: null,
      occludedOnSide: false,
    })),
  ];

  return {
    frame,
    heads,
    ball: {
      overhead: { x: s(600), y: s(500) },
      sideView: { x: refs.netX - s(100), y: refs.floorYAtNet - s(100) },
      heightPx: s(120),
    },
  };
}

function syntheticFloorContact(
  frame: number,
  resolution: VideoResolution,
  landingSide: Side,
): StoredPositioningFrame {
  const base = syntheticServeFormation(frame, resolution, landingSide === "left" ? "right" : "left");
  const refs = sideLayoutRefs(resolution);
  const s = (n: number) => scaleCoord(n, resolution);
  const ballX = landingSide === "left" ? s(600) : s(1320);
  return {
    ...base,
    ball: {
      overhead: { x: ballX, y: s(520) },
      sideView: {
        x: refs.netX + (landingSide === "left" ? -s(80) : s(80)),
        y: refs.floorYAtNet - s(4),
      },
      heightPx: s(10),
    },
  };
}

/** 本物の検出モデル差し替え前の CPU 経路（0141）。フレーム番号から決定的に点を置く。 */
export function syntheticPositioningFrame(
  frame: number,
  resolution: VideoResolution,
): StoredPositioningFrame {
  const inCycle = frame % RALLY_CYCLE_FRAMES;
  const servingSide: Side =
    Math.floor(frame / RALLY_CYCLE_FRAMES) % 2 === 0 ? "left" : "right";

  if (inCycle < SERVE_FORMATION_FRAMES) {
    return syntheticServeFormation(frame, resolution, servingSide);
  }
  if (inCycle === FLOOR_CONTACT_FRAME_IN_CYCLE) {
    return syntheticFloorContact(frame, resolution, servingSide);
  }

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
    const scale = resolution === "fhd" ? 1 : 2;
    const wobbleX = Math.sin(phase + slot.trackIndex) * 25 * scale;
    const wobbleY = Math.cos(phase * 0.7 + slot.u * 4) * 18 * scale;
    const overhead = {
      x: courtCenterX + sideOffset * scale + (slot.u - 0.5) * 600 * scale + wobbleX,
      y: courtCenterY + (slot.v - 0.5) * 400 * scale + wobbleY,
    };
    const jump = Math.max(0, Math.sin(phase * 2 + slot.trackIndex) * 40 * scale);
    const floorY = refs.floorYAtNet - jump;
    const sideView = {
      x: refs.netX + (slot.side === "left" ? -180 : 180) * scale + slot.u * 120 * scale,
      y: floorY,
    };
    const heightPx = heightPxFromSidePoint(refs, sideView);

    return {
      trackIndex: slot.trackIndex,
      side: slot.side,
      overhead,
      sideView,
      heightPx,
      occludedOnSide: false,
    };
  });

  const heads = applyOccludedHeightRules(rawHeads, refs);

  const ballOverhead = {
    x: courtCenterX + Math.sin(phase * 1.3) * 500 * (resolution === "fhd" ? 1 : 2),
    y: courtCenterY - 80 * (resolution === "fhd" ? 1 : 2) + Math.cos(phase) * 60 * (resolution === "fhd" ? 1 : 2),
  };
  const ballSide = {
    x: refs.netX + Math.sin(phase * 1.3) * 200 * (resolution === "fhd" ? 1 : 2),
    y: refs.floorYAtNet - 120 * (resolution === "fhd" ? 1 : 2) - Math.abs(Math.sin(phase * 2)) * 80 * (resolution === "fhd" ? 1 : 2),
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
