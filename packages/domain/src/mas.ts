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

function courtUv(
  corners: (typeof OVERHEAD_COURT_CORNERS)["fhd"],
  pixel: PixelPoint,
): { u: number; v: number } | null {
  const width = corners.topRight.x - corners.topLeft.x;
  const height = corners.bottomLeft.y - corners.topLeft.y;
  if (width === 0 || height === 0) return null;
  return {
    u: (pixel.x - corners.topLeft.x) / width,
    v: (pixel.y - corners.topLeft.y) / height,
  };
}

/** 0=端（マス1）〜 1=反対端（マス18）。範囲外はコート外 */
function masFromUnit(t: number): number | null {
  if (t < -1e-4 || t > 1 + 1e-4) return null;
  const clamped = Math.min(1, Math.max(0, t));
  return Math.min(18, Math.max(1, Math.round(clamped * 17) + 1));
}

/**
 * ピクセル → そのサイドのマス（ADR 0014）。
 * 縦軸はネット際=1・エンドライン=18。横軸は画像上（ボード上）=1・画像下=18。
 * コート矩形の外、または指定サイドの半面の外は null。
 */
export function overheadPixelToMas(
  resolution: VideoResolution,
  side: Side,
  pixel: PixelPoint,
): MasCell | null {
  const uv = courtUv(OVERHEAD_COURT_CORNERS[resolution], pixel);
  if (!uv) return null;
  if (uv.u < -1e-4 || uv.u > 1 + 1e-4 || uv.v < -1e-4 || uv.v > 1 + 1e-4) {
    return null;
  }

  const depth =
    side === "left" ? (0.5 - uv.u) / 0.5 : (uv.u - 0.5) / 0.5;
  const vertical = masFromUnit(depth);
  const horizontal = masFromUnit(uv.v);
  if (vertical == null || horizontal == null) return null;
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
