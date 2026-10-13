import { mkdir, readFile, rm, writeFile, appendFile } from "node:fs/promises";
import path from "node:path";
import type { PositioningStorePort } from "@vrc-volleyball/positioning";
import type { StoredPositioningFrame } from "@vrc-volleyball/domain";
import {
  POSITIONING_CHECKPOINT_FILENAME,
  POSITIONING_DIR_NAME,
  POSITIONING_FRAMES_FILENAME,
  isPositioningCheckpoint,
  parseFramesJsonl,
  serializeFrameLine,
  type PositioningCheckpoint,
} from "@vrc-volleyball/positioning";

function positioningDir(folderPath: string): string {
  return path.join(folderPath, POSITIONING_DIR_NAME);
}

async function ensureDir(folderPath: string): Promise<string> {
  const dir = positioningDir(folderPath);
  await mkdir(dir, { recursive: true });
  return dir;
}

export function createNodePositioningStore(): PositioningStorePort {
  return {
    async readCheckpoint(folderPath) {
      try {
        const raw = await readFile(
          path.join(positioningDir(folderPath), POSITIONING_CHECKPOINT_FILENAME),
          "utf8",
        );
        const parsed: unknown = JSON.parse(raw);
        return isPositioningCheckpoint(parsed) ? parsed : null;
      } catch {
        return null;
      }
    },

    async writeCheckpoint(folderPath, checkpoint: PositioningCheckpoint) {
      const dir = await ensureDir(folderPath);
      await writeFile(
        path.join(dir, POSITIONING_CHECKPOINT_FILENAME),
        JSON.stringify(checkpoint, null, 2),
        "utf8",
      );
    },

    async appendFrames(folderPath, frames: StoredPositioningFrame[]) {
      if (frames.length === 0) return;
      const dir = await ensureDir(folderPath);
      const body = frames.map((f) => serializeFrameLine(f)).join("");
      await appendFile(path.join(dir, POSITIONING_FRAMES_FILENAME), body, "utf8");
    },

    async clearPositioningData(folderPath) {
      await rm(positioningDir(folderPath), { recursive: true, force: true });
    },

    async readAllFrames(folderPath) {
      try {
        const raw = await readFile(
          path.join(positioningDir(folderPath), POSITIONING_FRAMES_FILENAME),
          "utf8",
        );
        return parseFramesJsonl(raw);
      } catch {
        return [];
      }
    },
  };
}
