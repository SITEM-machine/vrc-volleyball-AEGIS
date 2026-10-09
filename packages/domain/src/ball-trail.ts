import type { MatchFps } from "./import-validation.js";

/** ADR 0128, 0129 */
export function ballTrailFrameCount(fps: MatchFps): number {
  return fps === 30 ? 15 : 30;
}
