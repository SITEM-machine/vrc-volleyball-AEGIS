import { invoke } from "@tauri-apps/api/core";
import { join } from "@tauri-apps/api/path";
import { forgetMatchOpenHistory, type AppSettings } from "@vrc-volleyball/application";
import {
  ANALYSIS_LABEL_JA,
  buildOverlayMap,
  formatMissingMatchFilesJa,
  matchListAnalysisLabel,
  OVERHEAD_VIDEO_FILENAME,
  SIDE_VIDEO_FILENAME,
  clampSeekFrame,
  nextRallyIndex,
  prevRallyIndex,
  type TacticsFrameOverlay,
} from "@vrc-volleyball/domain";
import {
  mapDiscoveryToCompleteness,
  type DiscoveredMatch,
} from "@vrc-volleyball/infrastructure";
import { useCallback, useEffect, useState } from "react";
import {
  positioningStore,
  restartPositioningForMatch,
  restartProposalForMatch,
  resumeAnalysisForMatch,
  stopAnalysisForMatch,
} from "./analysisCoordinator";
import { DualPreview } from "./DualPreview";
import { RallyDetail } from "./RallyDetail";
import { RallyList } from "./RallyList";
import { saveAppSettings } from "./settingsStore";
import { TacticsBoard } from "./TacticsBoard";

export type MatchReviewProps = {
  match: DiscoveredMatch;
  settings: AppSettings;
  onSettingsChange: (settings: AppSettings) => void;
  onClose: () => void;
  onDeleted: (
    discovered: DiscoveredMatch[],
    settings: AppSettings,
  ) => void;
  refreshDiscovered: () => Promise<DiscoveredMatch[]>;
  onAnalysisUpdated: (
    discovered: DiscoveredMatch[],
    settings: AppSettings,
  ) => void;
};

export function MatchReview(props: MatchReviewProps) {
  const {
    match,
    settings,
    onSettingsChange,
    onClose,
    onDeleted,
    refreshDiscovered,
    onAnalysisUpdated,
  } = props;

  const record = match.record;
  const { incomplete, missing } = mapDiscoveryToCompleteness(match);
  const [overheadPath, setOverheadPath] = useState<string | null>(null);
  const [sidePath, setSidePath] = useState<string | null>(null);
  const [playheadFrame, setPlayheadFrame] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [overlayFrames, setOverlayFrames] = useState<
    ReadonlyMap<number, TacticsFrameOverlay> | null
  >(null);
  const [analysisBusy, setAnalysisBusy] = useState(false);
  const [selectedRallyIndex, setSelectedRallyIndex] = useState<number | null>(
    null,
  );

  const rallies = record?.rallies ?? [];
  const selectedRally =
    selectedRallyIndex != null ? (rallies[selectedRallyIndex] ?? null) : null;

  const matchEndFrame = record?.endFrame ?? 0;
  const matchStartFrame = record?.startFrame ?? 0;
  const fps = record?.fps ?? 30;

  useEffect(() => {
    if (incomplete) return;
    let cancelled = false;
    void (async () => {
      const oh = await join(match.folderPath, OVERHEAD_VIDEO_FILENAME);
      const sd = await join(match.folderPath, SIDE_VIDEO_FILENAME);
      await invoke("allow_preview_video_path", { path: oh });
      await invoke("allow_preview_video_path", { path: sd });
      if (cancelled) return;
      setOverheadPath(oh);
      setSidePath(sd);
      setPlayheadFrame(matchStartFrame);
    })();
    return () => {
      cancelled = true;
    };
  }, [incomplete, match.folderPath, matchStartFrame]);

  const reloadOverlays = useCallback(async () => {
    if (!record) return;
    const stored = await positioningStore.readAllFrames(match.folderPath);
    setOverlayFrames(
      buildOverlayMap(stored, record.resolution, record.displayNames),
    );
  }, [match.folderPath, record]);

  useEffect(() => {
    if (incomplete || !record) return;
    void reloadOverlays();
    const analysisActive =
      record.analysis.positioning === "running" ||
      record.analysis.positioning === "waiting" ||
      record.analysis.proposal === "running" ||
      record.analysis.proposal === "waiting";
    if (!analysisActive) return;
    const id = window.setInterval(() => void reloadOverlays(), 1500);
    return () => window.clearInterval(id);
  }, [incomplete, record, reloadOverlays, match.record?.analysis]);

  const selectRally = useCallback(
    (index: number) => {
      const rally = rallies[index];
      if (!rally) return;
      setSelectedRallyIndex(index);
      setPlaying(false);
      // ADR 0180: 補ったラリーはフレームを持たないので、開いてもシークしない
      if (rally.startFrame == null) return;
      setPlayheadFrame(
        clampSeekFrame(rally.startFrame, matchStartFrame, matchEndFrame),
      );
    },
    [matchEndFrame, matchStartFrame, rallies],
  );

  async function runAnalysisAction(
    action: (
      discovered: DiscoveredMatch[],
      settings: AppSettings,
    ) => Promise<{ discovered: DiscoveredMatch[]; settings: AppSettings }>,
  ) {
    setAnalysisBusy(true);
    try {
      const discovered = await refreshDiscovered();
      const result = await action(discovered, settings);
      onSettingsChange(result.settings);
      onAnalysisUpdated(result.discovered, result.settings);
      await reloadOverlays();
    } finally {
      setAnalysisBusy(false);
    }
  }

  const onPlayheadFrameChange = useCallback(
    (frame: number) => {
      setPlayheadFrame(
        clampSeekFrame(frame, matchStartFrame, matchEndFrame),
      );
    },
    [matchEndFrame, matchStartFrame],
  );

  async function onDeleteFolder() {
    setDeleteError(null);
    const ok = window.confirm(
      `次の試合フォルダを削除します。元の取り込み映像は消えません。\n\n${match.folderPath}`,
    );
    if (!ok) return;
    setDeleting(true);
    try {
      await invoke("delete_match_folder", { folderPath: match.folderPath });
      let nextSettings = forgetMatchOpenHistory(settings, match.folderPath);
      if (nextSettings.analysisActiveMatchId === match.folderPath) {
        nextSettings = { ...nextSettings, analysisActiveMatchId: null };
      }
      await saveAppSettings(nextSettings);
      onSettingsChange(nextSettings);
      const discovered = await refreshDiscovered();
      onDeleted(discovered, nextSettings);
    } catch (error) {
      setDeleteError(
        error instanceof Error ? error.message : String(error),
      );
    } finally {
      setDeleting(false);
    }
  }

  const title = record?.name ?? match.folderName;
  const analysisLabel =
    record != null
      ? matchListAnalysisLabel({
          matchId: match.folderPath,
          importedAtMs: record.importedAtMs,
          positioning: record.analysis.positioning,
          proposal: record.analysis.proposal,
          stoppedByUser: record.analysis.stoppedByUser,
          interruptedOnExit: record.analysis.interruptedOnExit,
        })
      : null;
  const progressText =
    record?.analysis.positioningLastFrame != null
      ? `位置取り: フレーム ${record.analysis.positioningLastFrame} / ${matchEndFrame}`
      : null;

  return (
    <div className="match-review">
      <header className="match-review-header">
        <button type="button" className="back-button" onClick={onClose}>
          ← 一覧に戻る
        </button>
        <div className="match-review-title">
          <h1>{title}</h1>
          {record?.analysis ? (
            <span className="muted match-review-sub">
              位置取りや提案の実行中も、この画面を開いたままにできます。
            </span>
          ) : null}
          {analysisLabel ? (
            <span className="badge badge-analysis">
              {ANALYSIS_LABEL_JA[analysisLabel]}
            </span>
          ) : null}
          {progressText ? (
            <span className="muted match-review-sub">{progressText}</span>
          ) : null}
        </div>
      </header>

      {record && !incomplete ? (
        <section className="analysis-controls" aria-label="解析操作">
          <button
            type="button"
            disabled={
              analysisBusy ||
              (record.analysis.positioning !== "running" &&
                record.analysis.proposal !== "running")
            }
            onClick={() =>
              void runAnalysisAction((d, s) =>
                stopAnalysisForMatch(d, s, match.folderPath),
              )
            }
          >
            止める
          </button>
          <button
            type="button"
            disabled={
              analysisBusy ||
              (record.analysis.positioning !== "stopped" &&
                record.analysis.proposal !== "stopped")
            }
            onClick={() =>
              void runAnalysisAction((d, s) =>
                resumeAnalysisForMatch(d, s, match.folderPath),
              )
            }
          >
            再開
          </button>
          <button
            type="button"
            disabled={analysisBusy || record.analysis.positioning === "running"}
            onClick={() => {
              const ok = window.confirm(
                "位置取りを最初からやり直します。取れた位置取りと提案は捨てます。",
              );
              if (!ok) return;
              void runAnalysisAction((d, s) =>
                restartPositioningForMatch(d, s, match.folderPath),
              );
            }}
          >
            位置取りをやり直す
          </button>
          <button
            type="button"
            disabled={
              analysisBusy ||
              record.analysis.positioning !== "idle" ||
              record.analysis.proposal === "running"
            }
            onClick={() => {
              const ok = window.confirm(
                "提案を最初からやり直します。直した内容も捨てます。",
              );
              if (!ok) return;
              void runAnalysisAction((d, s) =>
                restartProposalForMatch(d, s, match.folderPath),
              );
            }}
          >
            提案をやり直す
          </button>
        </section>
      ) : null}

      {incomplete ? (
        <section className="incomplete-panel" role="alert">
          <h2>試合フォルダの内容が欠けています</h2>
          <p>
            不足: {formatMissingMatchFilesJa(missing)}
          </p>
          <p className="incomplete-path">
            <span className="muted">場所:</span> {match.folderPath}
          </p>
          {deleteError ? <p className="error">{deleteError}</p> : null}
          <button
            type="button"
            disabled={deleting}
            onClick={() => void onDeleteFolder()}
          >
            {deleting ? "削除中…" : "試合フォルダを削除"}
          </button>
        </section>
      ) : (
        <div className="match-review-body">
          <aside className="match-review-side">
            <RallyList
              rallies={rallies}
              selectedIndex={selectedRallyIndex}
              onSelect={(index) => selectRally(index)}
            />
            <RallyDetail
              rally={selectedRally}
              rallyNumber={
                selectedRallyIndex != null ? selectedRallyIndex + 1 : null
              }
              hasPrev={
                selectedRallyIndex != null &&
                prevRallyIndex(selectedRallyIndex) != null
              }
              hasNext={
                selectedRallyIndex != null &&
                nextRallyIndex(selectedRallyIndex, rallies.length) != null
              }
              onPrev={() => {
                if (selectedRallyIndex == null) return;
                const pi = prevRallyIndex(selectedRallyIndex);
                if (pi != null) selectRally(pi);
              }}
              onNext={() => {
                if (selectedRallyIndex == null) return;
                const ni = nextRallyIndex(selectedRallyIndex, rallies.length);
                if (ni != null) selectRally(ni);
              }}
            />
          </aside>
          <div className="match-review-main">
            <div className="match-review-preview">
              <DualPreview
                mode="review"
                layout="separate"
                fps={fps}
                overheadPath={overheadPath}
                sidePath={sidePath}
                playheadFrame={playheadFrame}
                onPlayheadFrameChange={onPlayheadFrameChange}
                matchStartFrame={matchStartFrame}
                matchEndFrame={matchEndFrame}
                sourceLastFrame={matchEndFrame}
                playbackStopFrame={selectedRally?.endFrame ?? undefined}
                playing={playing}
                onPlayingChange={setPlaying}
              />
            </div>
            <TacticsBoard
              playheadFrame={playheadFrame}
              fps={fps}
              frames={overlayFrames}
              plays={selectedRally?.plays ?? []}
            />
          </div>
        </div>
      )}
    </div>
  );
}
