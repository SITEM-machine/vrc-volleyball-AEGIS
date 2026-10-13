import type { VideoResolution } from "./import-validation.js";
import type { Side } from "./rally.js";

export type MasCell = {
  side: Side;
  vertical: number;
  horizontal: number;
};

export type PixelPoint = { x: number; y: number };

/** ADR 0021: FHD / 4K 同梱。基準は本番並列元 `2026-10-11 22-30-39.mp4` 分割後見下ろし。4K は FHD×2 */
const OVERHEAD_COURT_CORNERS: Record<
  VideoResolution,
  { topLeft: PixelPoint; topRight: PixelPoint; bottomLeft: PixelPoint; bottomRight: PixelPoint }
> = {
  fhd: {
    topLeft: { x: 347, y: 231 },
    topRight: { x: 1573, y: 231 },
    bottomLeft: { x: 347, y: 838 },
    bottomRight: { x: 1573, y: 838 },
  },
  "4k": {
    topLeft: { x: 694, y: 462 },
    topRight: { x: 3146, y: 462 },
    bottomLeft: { x: 694, y: 1676 },
    bottomRight: { x: 3146, y: 1676 },
  },
};

/** ADR 0157: 横カメラの3基準点。同じ本番並列元の右半分。4K は FHD×2 */
export type SideLayoutRefs = {
  netX: number;
  floorYAtNet: number;
  netTopY: number;
};

const SIDE_LAYOUT_REFS: Record<VideoResolution, SideLayoutRefs> = {
  fhd: { netX: 946, floorYAtNet: 704, netTopY: 384 },
  "4k": { netX: 1892, floorYAtNet: 1408, netTopY: 768 },
};

export function sideLayoutRefs(resolution: VideoResolution): SideLayoutRefs {
  return SIDE_LAYOUT_REFS[resolution];
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

function bilinear(
  corners: (typeof OVERHEAD_COURT_CORNERS)["fhd"],
  u: number,
  v: number,
): PixelPoint {
  const top = {
    x: lerp(corners.topLeft.x, corners.topRight.x, u),
    y: lerp(corners.topLeft.y, corners.topRight.y, u),
  };
  const bottom = {
    x: lerp(corners.bottomLeft.x, corners.bottomRight.x, u),
    y: lerp(corners.bottomLeft.y, corners.bottomRight.y, u),
  };
  return {
    x: lerp(top.x, bottom.x, v),
    y: lerp(top.y, bottom.y, v),
  };
}

/** ピクセル → マス番号（1–18）。外側は null → コート外表示 */
export function overheadPixelToMas(
  resolution: VideoResolution,
  side: Side,
  pixel: PixelPoint,
): MasCell | null {
  const corners = OVERHEAD_COURT_CORNERS[resolution];
  // 逆算: 最近傍グリッド（固定割付けの簡易版）
  let best: { u: number; v: number; dist: number } | null = null;
  const steps = 18;
  for (let vi = 0; vi <= steps; vi++) {
    for (let ui = 0; ui <= steps; ui++) {
      const u = ui / steps;
      const v = vi / steps;
      const p = bilinear(corners, u, v);
      const dist = (p.x - pixel.x) ** 2 + (p.y - pixel.y) ** 2;
      if (!best || dist < best.dist) {
        best = { u, v, dist };
      }
    }
  }
  if (!best) return null;

  const vertical = Math.min(18, Math.max(1, Math.round(best.v * 17) + 1));
  const horizontal = Math.min(18, Math.max(1, Math.round(best.u * 17) + 1));
  return { side, vertical, horizontal };
}

/** ADR 0016 */
export function formatMasDisplay(cell: MasCell | null): string {
  if (!cell) return "コート外";
  const sideLabel = cell.side === "left" ? "左" : "右";
  return `${sideLabel} ${cell.vertical}-${cell.horizontal}`;
}

export function isOnCourt(cell: MasCell | null): boolean {
  if (!cell) return false;
  return (
    cell.vertical >= 1 &&
    cell.vertical <= 18 &&
    cell.horizontal >= 1 &&
    cell.horizontal <= 18
  );
}
