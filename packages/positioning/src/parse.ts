import type { StoredPositioningFrame } from "@vrc-volleyball/domain";

export function parseFramesJsonl(text: string): StoredPositioningFrame[] {
  const lines = text.split("\n").filter((l) => l.trim().length > 0);
  const frames: StoredPositioningFrame[] = [];
  for (const line of lines) {
    try {
      const parsed = JSON.parse(line) as StoredPositioningFrame;
      if (typeof parsed.frame === "number") frames.push(parsed);
    } catch {
      // 壊れた行はスキップ
    }
  }
  return frames;
}

export function serializeFrameLine(frame: StoredPositioningFrame): string {
  return `${JSON.stringify(frame)}\n`;
}
