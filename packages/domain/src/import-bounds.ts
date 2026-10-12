/** 取り込み時の試合開始・終了（元映像上のフレーム番号、終端は inclusive） */

export function defaultImportBounds(sourceLastFrame: number): {
  startFrame: number;
  endFrame: number;
} {
  const last = Math.max(0, sourceLastFrame);
  return { startFrame: 0, endFrame: last };
}

export function validateImportBounds(
  startFrame: number,
  endFrame: number,
  sourceLastFrame: number,
): boolean {
  if (startFrame < 0 || endFrame < 0) return false;
  if (endFrame < startFrame) return false;
  if (endFrame > sourceLastFrame) return false;
  return true;
}

/** ADR 0151: 1画面別では両方の映像に同じ区間が収まること */
export function validateSeparateImportBounds(
  startFrame: number,
  endFrame: number,
  overheadLastFrame: number,
  sideLastFrame: number,
): boolean {
  const sharedLast = Math.min(overheadLastFrame, sideLastFrame);
  return validateImportBounds(startFrame, endFrame, sharedLast);
}

export function matchFolderFrameRange(
  sourceStartFrame: number,
  sourceEndFrame: number,
): { startFrame: number; endFrame: number } {
  return {
    startFrame: 0,
    endFrame: sourceEndFrame - sourceStartFrame,
  };
}

export function clampImportStartFrame(
  start: number,
  end: number,
  sourceLastFrame: number,
): number {
  const maxStart = Math.min(end, sourceLastFrame);
  return Math.min(Math.max(0, start), maxStart);
}

export function clampImportEndFrame(
  start: number,
  end: number,
  sourceLastFrame: number,
): number {
  const minEnd = Math.max(0, start);
  return Math.min(Math.max(minEnd, end), sourceLastFrame);
}
