import {
  planImportMatch,
  type ImportDisplayNames,
} from "@vrc-volleyball/application";
import {
  defaultImportBounds,
  initialImportFps,
  splitHalfDimensions,
  validateParallelImportSource,
  type MatchFps,
} from "@vrc-volleyball/domain";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { open } from "@tauri-apps/plugin-dialog";
import { useEffect, useMemo, useState } from "react";
import { completeImportAnalysisQueue } from "./analysisCoordinator";
import { DualPreview } from "./DualPreview";
import { importRejectMessage } from "./importMessages";
import { discoverMatchesTauri } from "./matchDiscovery";
import { writeMatchRecord } from "./matchStore";
import type { AppSettings } from "@vrc-volleyball/application";

type Mp4Probe = {
  width: number;
  height: number;
  lastFrame: number;
  metadataFps: number | null;
};

type ImportWriteProgress = {
  overall: number;
  label: string;
};

type Props = {
  settings: AppSettings;
  onImported: (
    discovered: Awaited<ReturnType<typeof discoverMatchesTauri>>,
    settings: AppSettings,
  ) => void;
};

const EMPTY_NAMES: ImportDisplayNames = {
  left: ["", "", "", ""],
  right: ["", "", "", ""],
};

export function ImportPanel({ settings, onImported }: Props) {
  const [mode, setMode] = useState<"parallel" | "separate">("parallel");
  const [parallelPath, setParallelPath] = useState<string | null>(null);
  const [overheadPath, setOverheadPath] = useState<string | null>(null);
  const [sidePath, setSidePath] = useState<string | null>(null);
  const [probeParallel, setProbeParallel] = useState<Mp4Probe | null>(null);
  const [probeOverhead, setProbeOverhead] = useState<Mp4Probe | null>(null);
  const [probeSide, setProbeSide] = useState<Mp4Probe | null>(null);
  const [fps, setFps] = useState<MatchFps>(30);
  const [matchStartFrame, setMatchStartFrame] = useState(0);
  const [matchEndFrame, setMatchEndFrame] = useState(0);
  const [playheadFrame, setPlayheadFrame] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [displayNames, setDisplayNames] =
    useState<ImportDisplayNames>(EMPTY_NAMES);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [writeProgress, setWriteProgress] = useState<ImportWriteProgress | null>(
    null,
  );

  useEffect(() => {
    if (!busy) return;
    let unlisten: (() => void) | undefined;
    void listen<ImportWriteProgress>("import-write-progress", (event) => {
      setWriteProgress(event.payload);
    }).then((fn) => {
      unlisten = fn;
    });
    return () => {
      unlisten?.();
    };
  }, [busy]);

  const previewReady = useMemo(() => {
    if (mode === "parallel") {
      return parallelPath !== null && probeParallel !== null;
    }
    return (
      overheadPath !== null &&
      sidePath !== null &&
      probeOverhead !== null &&
      probeSide !== null
    );
  }, [
    mode,
    overheadPath,
    parallelPath,
    probeOverhead,
    probeParallel,
    probeSide,
    sidePath,
  ]);

  const sourceLastFrame = useMemo(() => {
    if (mode === "parallel") return probeParallel?.lastFrame ?? 0;
    if (!probeOverhead || !probeSide) return 0;
    return Math.min(probeOverhead.lastFrame, probeSide.lastFrame);
  }, [mode, probeOverhead, probeParallel, probeSide]);

  function applyBounds(lastFrame: number) {
    const bounds = defaultImportBounds(lastFrame);
    setMatchStartFrame(bounds.startFrame);
    setMatchEndFrame(bounds.endFrame);
    setPlayheadFrame(bounds.startFrame);
  }

  async function probePath(path: string): Promise<Mp4Probe> {
    return invoke<Mp4Probe>("probe_mp4_video", { path });
  }

  async function allowPreviewPath(path: string): Promise<void> {
    await invoke("allow_preview_video_path", { path });
  }

  async function pickParallel() {
    setError(null);
    const selected = await open({
      multiple: false,
      filters: [{ name: "MP4", extensions: ["mp4"] }],
    });
    if (typeof selected !== "string") return;
    try {
      const probe = await probePath(selected);
      const name = selected.split(/[/\\]/).pop() ?? selected;
      const validation = validateParallelImportSource({
        filename: name,
        width: probe.width,
        height: probe.height,
        declaredFps: 30,
      });
      if (!validation.ok) {
        setError(importRejectMessage(validation.reason));
        return;
      }
      await allowPreviewPath(selected);
      setParallelPath(selected);
      setProbeParallel(probe);
      setOverheadPath(null);
      setSidePath(null);
      setProbeOverhead(null);
      setProbeSide(null);
      const initial = initialImportFps(probe.metadataFps, null);
      setFps(initial);
      applyBounds(probe.lastFrame);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function pickSeparate(kind: "overhead" | "side") {
    setError(null);
    const selected = await open({
      multiple: false,
      filters: [{ name: "MP4", extensions: ["mp4"] }],
    });
    if (typeof selected !== "string") return;
    try {
      await allowPreviewPath(selected);
      const probe = await probePath(selected);
      if (kind === "overhead") {
        setOverheadPath(selected);
        setProbeOverhead(probe);
      } else {
        setSidePath(selected);
        setProbeSide(probe);
      }
      setParallelPath(null);
      setProbeParallel(null);

      const oh = kind === "overhead" ? probe : probeOverhead;
      const sd = kind === "side" ? probe : probeSide;
      if (oh && sd) {
        setFps(initialImportFps(oh.metadataFps, sd.metadataFps));
        applyBounds(Math.min(oh.lastFrame, sd.lastFrame));
      } else if (oh) {
        setFps(initialImportFps(oh.metadataFps, null));
        applyBounds(oh.lastFrame);
      } else if (sd) {
        setFps(initialImportFps(null, sd.metadataFps));
        applyBounds(sd.lastFrame);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  function switchToSeparate() {
    setMode("separate");
    setParallelPath(null);
    setProbeParallel(null);
    setPlaying(false);
  }

  function switchToParallel() {
    setMode("parallel");
    setOverheadPath(null);
    setSidePath(null);
    setProbeOverhead(null);
    setProbeSide(null);
    setPlaying(false);
  }

  function updateDisplayName(
    side: "left" | "right",
    index: number,
    value: string,
  ) {
    setDisplayNames((prev) => {
      const next = { ...prev, [side]: [...prev[side]] };
      next[side][index] = value;
      return next;
    });
  }

  async function submit() {
    setError(null);
    if (!previewReady) {
      setError("映像を選び、並べプレビューで試合区間を決めてください。");
      return;
    }
    setBusy(true);
    setWriteProgress(null);
    setPlaying(false);
    try {
      await invoke("begin_import_write");
      const matchesDir = await invoke<string>("ensure_matches_root");
      const discovered = await discoverMatchesTauri(matchesDir);

      const plan =
        mode === "parallel"
          ? planImportMatch({
              mode: "parallel",
              sourceFilename:
                parallelPath!.split(/[/\\]/).pop() ?? parallelPath!,
              sourceWidth: probeParallel!.width,
              sourceHeight: probeParallel!.height,
              sourceLastFrame: probeParallel!.lastFrame,
              fps,
              sourceStartFrame: matchStartFrame,
              sourceEndFrame: matchEndFrame,
              importedAtMs: Date.now(),
              existingFolderNames: discovered.map((d) => d.folderName),
              displayNames,
            })
          : planImportMatch({
              mode: "separate",
              overheadFilename:
                overheadPath!.split(/[/\\]/).pop() ?? overheadPath!,
              sideFilename: sidePath!.split(/[/\\]/).pop() ?? sidePath!,
              overheadWidth: probeOverhead!.width,
              overheadHeight: probeOverhead!.height,
              sideWidth: probeSide!.width,
              sideHeight: probeSide!.height,
              overheadLastFrame: probeOverhead!.lastFrame,
              sideLastFrame: probeSide!.lastFrame,
              fps,
              sourceStartFrame: matchStartFrame,
              sourceEndFrame: matchEndFrame,
              importedAtMs: Date.now(),
              existingFolderNames: discovered.map((d) => d.folderName),
              displayNames,
            });

      if (!plan.ok) {
        setError(`取り込みできません: ${importRejectMessage(plan.reason)}`);
        return;
      }

      const halfWidth =
        plan.mode === "parallel"
          ? splitHalfDimensions(plan.record.resolution).width
          : undefined;

      const folderPath = await invoke<string>("prepare_import_dir", {
        matchesRoot: matchesDir,
        folderName: plan.folderName,
      });

      try {
        await writeMatchRecord(folderPath, plan.record);

        await invoke<string>("import_match_videos", {
          matchesRoot: matchesDir,
          folderName: plan.folderName,
          mode: plan.mode,
          parallelSrc: parallelPath,
          overheadSrc: overheadPath,
          sideSrc: sidePath,
          startFrame: matchStartFrame,
          endFrame: matchEndFrame,
          fps,
          halfWidth,
        });
      } catch (writeError) {
        await invoke("rollback_import_folder", { folderPath });
        throw writeError;
      }

      let nextDiscovered = await discoverMatchesTauri(matchesDir);
      const result = await completeImportAnalysisQueue(
        nextDiscovered,
        settings,
        folderPath,
        plan.record.importedAtMs,
      );
      nextDiscovered = result.discovered;
      onImported(nextDiscovered, result.settings);
      switchToParallel();
      setDisplayNames(EMPTY_NAMES);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      setWriteProgress(null);
    }
  }

  async function cancelWrite() {
    await invoke("cancel_import_write");
  }

  return (
    <section className="import-panel">
      <h2>新しい試合を取り込む</h2>
      {mode === "parallel" ? (
        <>
          <p className="muted">
            左に見下ろし・右に横が並んだ1本の映像（3840×1080 または
            7680×2160）を選びます。
          </p>
          <button type="button" onClick={() => void pickParallel()}>
            2画面並列の映像を選ぶ
          </button>
          <button type="button" className="linkish" onClick={switchToSeparate}>
            見下ろしと横を別ファイルで選ぶ
          </button>
          {parallelPath ? (
            <p className="path">{parallelPath.split(/[/\\]/).pop()}</p>
          ) : null}
        </>
      ) : (
        <>
          <p className="muted">見下ろしと横をそれぞれ FHD または 4K で選びます。</p>
          <div className="import-separate-picks">
            <button type="button" onClick={() => void pickSeparate("overhead")}>
              見下ろしを選ぶ
            </button>
            <span className="path">{overheadPath?.split(/[/\\]/).pop() ?? "未選択"}</span>
            <button type="button" onClick={() => void pickSeparate("side")}>
              横を選ぶ
            </button>
            <span className="path">{sidePath?.split(/[/\\]/).pop() ?? "未選択"}</span>
          </div>
          <button type="button" className="linkish" onClick={switchToParallel}>
            2画面並列の1本に戻る
          </button>
        </>
      )}

      {previewReady ? (
        <>
          <DualPreview
            layout={mode}
            fps={fps}
            parallelPath={parallelPath}
            overheadPath={overheadPath}
            sidePath={sidePath}
            playheadFrame={playheadFrame}
            onPlayheadFrameChange={setPlayheadFrame}
            matchStartFrame={matchStartFrame}
            matchEndFrame={matchEndFrame}
            onMatchStartFrameChange={setMatchStartFrame}
            onMatchEndFrameChange={setMatchEndFrame}
            sourceLastFrame={
              mode === "parallel"
                ? (probeParallel?.lastFrame ?? 0)
                : sourceLastFrame
            }
            playing={playing}
            onPlayingChange={setPlaying}
          />
          <label>
            毎秒コマ数
            <select
              value={fps}
              onChange={(e) =>
                setFps(Number(e.currentTarget.value) as MatchFps)
              }
            >
              <option value={30}>30</option>
              <option value={60}>60</option>
            </select>
          </label>
        </>
      ) : null}

      <details className="display-names">
        <summary>表示名（任意）</summary>
        <div className="display-names-grid">
          <div>
            <strong>左サイド</strong>
            {[0, 1, 2, 3].map((i) => (
              <input
                key={`l-${i}`}
                type="text"
                value={displayNames.left[i] ?? ""}
                placeholder={`左 ${i + 1}`}
                onChange={(e) =>
                  updateDisplayName("left", i, e.currentTarget.value)
                }
              />
            ))}
          </div>
          <div>
            <strong>右サイド</strong>
            {[0, 1, 2, 3].map((i) => (
              <input
                key={`r-${i}`}
                type="text"
                value={displayNames.right[i] ?? ""}
                placeholder={`右 ${i + 1}`}
                onChange={(e) =>
                  updateDisplayName("right", i, e.currentTarget.value)
                }
              />
            ))}
          </div>
        </div>
      </details>

      {error ? <p className="error">{error}</p> : null}
      {busy && writeProgress ? (
        <div className="import-write-progress" aria-live="polite">
          <div className="import-write-progress-label">
            書き出し中: {writeProgress.label}（
            {Math.floor(writeProgress.overall * 100)}%）
          </div>
          <progress
            className="import-write-progress-bar"
            max={100}
            value={Math.floor(writeProgress.overall * 100)}
          />
        </div>
      ) : busy ? (
        <p className="muted import-write-progress-wait">書き出しを開始しています…</p>
      ) : null}
      <div className="import-actions">
        <button type="button" disabled={busy || !previewReady} onClick={() => void submit()}>
          {busy ? "書き出し中…" : "確定して取り込む"}
        </button>
        {busy ? (
          <button type="button" onClick={() => void cancelWrite()}>
            キャンセル
          </button>
        ) : null}
      </div>
    </section>
  );
}
