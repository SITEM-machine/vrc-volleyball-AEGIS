import { invoke } from "@tauri-apps/api/core";
import { join } from "@tauri-apps/api/path";
import { forgetMatchOpenHistory, type AppSettings } from "@vrc-volleyball/application";
import {
  formatMissingMatchFilesJa,
  OVERHEAD_VIDEO_FILENAME,
  SIDE_VIDEO_FILENAME,
  clampSeekFrame,
} from "@vrc-volleyball/domain";
import {
  mapDiscoveryToCompleteness,
  type DiscoveredMatch,
} from "@vrc-volleyball/infrastructure";
import { useCallback, useEffect, useState } from "react";
import { DualPreview } from "./DualPreview";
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
};

export function MatchReview(props: MatchReviewProps) {
  const {
    match,
    settings,
    onSettingsChange,
    onClose,
    onDeleted,
    refreshDiscovered,
  } = props;

  const record = match.record;
  const { incomplete, missing } = mapDiscoveryToCompleteness(match);
  const [overheadPath, setOverheadPath] = useState<string | null>(null);
  const [sidePath, setSidePath] = useState<string | null>(null);
  const [playheadFrame, setPlayheadFrame] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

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
        </div>
      </header>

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
              playing={playing}
              onPlayingChange={setPlaying}
            />
          </div>
          <TacticsBoard playheadFrame={playheadFrame} frames={null} />
        </div>
      )}
    </div>
  );
}
