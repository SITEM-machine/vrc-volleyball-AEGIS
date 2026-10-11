import {
  DEFAULT_APP_SETTINGS,
  type AppSettings,
} from "@vrc-volleyball/application";
import { readTextFile, writeTextFile } from "@tauri-apps/plugin-fs";
import { invoke } from "@tauri-apps/api/core";
import { join } from "@tauri-apps/api/path";

const SETTINGS_FILE = "settings.json";

export async function loadAppSettings(): Promise<AppSettings> {
  const dir = await invoke<string>("app_settings_dir");
  const path = await join(dir, SETTINGS_FILE);
  try {
    const raw = await readTextFile(path);
    const parsed = JSON.parse(raw) as AppSettings;
    return {
      ...DEFAULT_APP_SETTINGS,
      ...parsed,
      analysisActiveMatchId:
        parsed.analysisActiveMatchId ?? DEFAULT_APP_SETTINGS.analysisActiveMatchId,
    };
  } catch {
    return { ...DEFAULT_APP_SETTINGS };
  }
}

export async function saveAppSettings(settings: AppSettings): Promise<void> {
  const dir = await invoke<string>("app_settings_dir");
  const path = await join(dir, SETTINGS_FILE);
  await writeTextFile(path, JSON.stringify(settings, null, 2));
}
