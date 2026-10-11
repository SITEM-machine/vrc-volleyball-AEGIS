import { planImportMatch } from "@vrc-volleyball/application";
import type { MatchFps, VideoResolution } from "@vrc-volleyball/domain";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { useState } from "react";
import { completeImportAnalysisQueue } from "./analysisCoordinator";
import { discoverMatchesTauri } from "./matchDiscovery";
import { writeMatchRecord } from "./matchStore";
import type { AppSettings } from "@vrc-volleyball/application";

type Props = {
  settings: AppSettings;
  onImported: (discovered: Awaited<ReturnType<typeof discoverMatchesTauri>>, settings: AppSettings) => void;
};

export function ImportPanel({ settings, onImported }: Props) {
  const [overheadPath, setOverheadPath] = useState<string | null>(null);
  const [sidePath, setSidePath] = useState<string | null>(null);
  const [fps, setFps] = useState<MatchFps>(30);
  const [resolution, setResolution] = useState<VideoResolution>("fhd");
  const [startFrame, setStartFrame] = useState(0);
  const [endFrame, setEndFrame] = useState(900);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function pick(kind: "overhead" | "side") {
    const selected = await open({
      multiple: false,
      filters: [{ name: "MP4", extensions: ["mp4"] }],
    });
    if (typeof selected === "string") {
      if (kind === "overhead") setOverheadPath(selected);
      else setSidePath(selected);
    }
  }

  async function submit() {
    setError(null);
    if (!overheadPath || !sidePath) {
      setError("見下ろしと横の映像を選んでください。");
      return;
    }
    setBusy(true);
    try {
      const matchesDir = await invoke<string>("ensure_matches_root");
      const discovered = await discoverMatchesTauri(matchesDir);
      const overheadName =
        overheadPath.split(/[/\\]/).pop() ?? overheadPath;
      const sideName = sidePath.split(/[/\\]/).pop() ?? sidePath;

      const plan = planImportMatch({
        overheadFilename: overheadName,
        sideFilename: sideName,
        resolution,
        fps,
        startFrame,
        endFrame,
        importedAtMs: Date.now(),
        existingFolderNames: discovered.map((d) => d.folderName),
      });

      if (!plan.ok) {
        setError(`取り込みできません: ${plan.reason}`);
        return;
      }

      const folderPath = await invoke<string>("import_match_videos", {
        matchesRoot: matchesDir,
        folderName: plan.folderName,
        overheadSrc: overheadPath,
        sideSrc: sidePath,
      });

      await writeMatchRecord(folderPath, plan.record);

      let nextDiscovered = await discoverMatchesTauri(matchesDir);
      const result = await completeImportAnalysisQueue(
        nextDiscovered,
        settings,
        folderPath,
        plan.record.importedAtMs,
      );
      nextDiscovered = result.discovered;
      onImported(nextDiscovered, result.settings);
      setOverheadPath(null);
      setSidePath(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="import-panel">
      <h2>新しい試合を取り込む</h2>
      <div className="import-grid">
        <label>
          見下ろし
          <button type="button" onClick={() => void pick("overhead")}>
            ファイルを選ぶ
          </button>
          <span className="path">{overheadPath ?? "未選択"}</span>
        </label>
        <label>
          横
          <button type="button" onClick={() => void pick("side")}>
            ファイルを選ぶ
          </button>
          <span className="path">{sidePath ?? "未選択"}</span>
        </label>
        <label>
          毎秒コマ数
          <select
            value={fps}
            onChange={(e) => setFps(Number(e.currentTarget.value) as MatchFps)}
          >
            <option value={30}>30</option>
            <option value={60}>60</option>
          </select>
        </label>
        <label>
          解像度
          <select
            value={resolution}
            onChange={(e) =>
              setResolution(e.currentTarget.value as VideoResolution)
            }
          >
            <option value="fhd">FHD</option>
            <option value="4k">4K</option>
          </select>
        </label>
        <label>
          試合開始フレーム
          <input
            type="number"
            min={0}
            value={startFrame}
            onChange={(e) => setStartFrame(Number(e.currentTarget.value))}
          />
        </label>
        <label>
          試合終了フレーム
          <input
            type="number"
            min={0}
            value={endFrame}
            onChange={(e) => setEndFrame(Number(e.currentTarget.value))}
          />
        </label>
      </div>
      {error ? <p className="error">{error}</p> : null}
      <button type="button" disabled={busy} onClick={() => void submit()}>
        {busy ? "取り込み中…" : "取り込む"}
      </button>
    </section>
  );
}
