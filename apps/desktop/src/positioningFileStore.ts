import { mkdir, readTextFile, remove, writeTextFile } from "@tauri-apps/plugin-fs";
import { join } from "@tauri-apps/api/path";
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

async function positioningDir(folderPath: string): Promise<string> {
  return join(folderPath, POSITIONING_DIR_NAME);
}

export function createTauriPositioningStore(): PositioningStorePort {
  return {
    async readCheckpoint(folderPath) {
      try {
        const path = await join(
          folderPath,
          POSITIONING_DIR_NAME,
          POSITIONING_CHECKPOINT_FILENAME,
        );
        const raw = await readTextFile(path);
        const parsed: unknown = JSON.parse(raw);
        return isPositioningCheckpoint(parsed) ? parsed : null;
      } catch {
        return null;
      }
    },

    async writeCheckpoint(folderPath, checkpoint: PositioningCheckpoint) {
      const dir = await positioningDir(folderPath);
      await mkdir(dir, { recursive: true });
      const path = await join(dir, POSITIONING_CHECKPOINT_FILENAME);
      await writeTextFile(path, JSON.stringify(checkpoint, null, 2));
    },

    async appendFrames(folderPath, frames: StoredPositioningFrame[]) {
      if (frames.length === 0) return;
      const dir = await positioningDir(folderPath);
      await mkdir(dir, { recursive: true });
      const path = await join(dir, POSITIONING_FRAMES_FILENAME);
      const body = frames.map((f) => serializeFrameLine(f)).join("");
      let existing = "";
      try {
        existing = await readTextFile(path);
      } catch {
        existing = "";
      }
      await writeTextFile(path, `${existing}${body}`);
    },

    async clearPositioningData(folderPath) {
      try {
        const dir = await positioningDir(folderPath);
        await remove(dir, { recursive: true });
      } catch {
        // 無ければよい
      }
    },

    async readAllFrames(folderPath) {
      try {
        const path = await join(
          folderPath,
          POSITIONING_DIR_NAME,
          POSITIONING_FRAMES_FILENAME,
        );
        const raw = await readTextFile(path);
        return parseFramesJsonl(raw);
      } catch {
        return [];
      }
    },
  };
}
