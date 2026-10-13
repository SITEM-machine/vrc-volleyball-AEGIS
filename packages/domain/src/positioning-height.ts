import type { PixelPoint } from "./mas.js";
import type { SideLayoutRefs } from "./mas.js";

/** ADR 0015: 横カメラの y を内部高さピクセルとして扱う（床〜網上端の同梱基準） */
export function heightPxFromSidePoint(
  refs: SideLayoutRefs,
  sidePoint: PixelPoint,
): number {
  const floor = refs.floorYAtNet;
  const top = refs.netTopY;
  const t = (sidePoint.y - top) / (floor - top);
  return Math.max(0, Math.min(1, t)) * (floor - top);
}

export type HeadSample = {
  trackIndex: number;
  side: "left" | "right";
  overhead: PixelPoint | null;
  sideView: PixelPoint | null;
  heightPx: number | null;
  occludedOnSide: boolean;
};

/** ADR 0004: 横に写らない頭は、同じ縦位置の手前の頭と同じ高さ・同じ side.x */
export function applyOccludedHeightRules(
  heads: HeadSample[],
  refs: SideLayoutRefs,
): HeadSample[] {
  const withSide = heads.map((h) => {
    if (!h.sideView) {
      return { ...h, occludedOnSide: true };
    }
    const heightPx =
      h.heightPx ??
      heightPxFromSidePoint(refs, h.sideView);
    return { ...h, heightPx, occludedOnSide: false };
  });

  const bySideX = [...withSide]
    .filter((h) => h.sideView && !h.occludedOnSide)
    .sort((a, b) => (a.sideView!.x - b.sideView!.x));

  return withSide.map((h) => {
    if (!h.occludedOnSide || !h.overhead) return h;
    const ohX = h.overhead.x;
    let occluder: HeadSample | null = null;
    for (const candidate of bySideX) {
      if (candidate.side !== h.side) continue;
      if (candidate.trackIndex === h.trackIndex) continue;
      if (!candidate.sideView) continue;
      if (Math.abs(candidate.overhead!.x - ohX) < 80) {
        occluder = candidate;
        break;
      }
    }
    if (!occluder?.sideView || occluder.heightPx == null) return h;
    return {
      ...h,
      sideView: { x: occluder.sideView.x, y: occluder.sideView.y },
      heightPx: occluder.heightPx,
      occludedOnSide: true,
    };
  });
}
