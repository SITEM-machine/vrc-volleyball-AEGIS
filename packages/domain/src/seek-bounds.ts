export function clampSeekFrame(
  frame: number,
  matchStartFrame: number,
  matchEndFrame: number,
): number {
  return Math.min(Math.max(frame, matchStartFrame), matchEndFrame);
}

export function clampStartFrame(
  start: number,
  end: number,
  matchStartFrame: number,
  matchEndFrame: number,
): number {
  const clampedEnd = clampSeekFrame(end, matchStartFrame, matchEndFrame);
  const maxStart = Math.min(clampedEnd, matchEndFrame);
  return clampSeekFrame(start, matchStartFrame, maxStart);
}

export function clampEndFrame(
  start: number,
  end: number,
  matchStartFrame: number,
  matchEndFrame: number,
): number {
  const clampedStart = clampSeekFrame(start, matchStartFrame, matchEndFrame);
  const minEnd = Math.max(clampedStart, matchStartFrame);
  return clampSeekFrame(end, minEnd, matchEndFrame);
}
