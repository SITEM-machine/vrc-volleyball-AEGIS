import { convertFileSrc } from "@tauri-apps/api/core";
import type { MatchFps } from "@vrc-volleyball/domain";
import {
  clampImportEndFrame,
  clampImportStartFrame,
} from "@vrc-volleyball/domain";
import { useEffect, useRef } from "react";

export type DualPreviewProps = {
  /** import: 取り込み区間 UI。review: シークのみ（0120） */
  mode?: "import" | "review";
  layout: "parallel" | "separate";
  fps: MatchFps;
  parallelPath?: string | null;
  overheadPath?: string | null;
  sidePath?: string | null;
  playheadFrame: number;
  onPlayheadFrameChange: (frame: number) => void;
  matchStartFrame: number;
  matchEndFrame: number;
  onMatchStartFrameChange?: (frame: number) => void;
  onMatchEndFrameChange?: (frame: number) => void;
  sourceLastFrame: number;
  /** 見直し: ラリー終了など再生停止フレーム（0124）。未指定時は matchEndFrame */
  playbackStopFrame?: number;
  playing: boolean;
  onPlayingChange: (playing: boolean) => void;
};

function frameToTime(frame: number, fps: MatchFps): number {
  return frame / fps;
}

function PreviewVideo({
  src,
  cropSide,
  time,
  playing,
  onTimeUpdate,
  onEnded,
}: {
  src: string;
  cropSide?: "left" | "right";
  time: number;
  playing: boolean;
  onTimeUpdate: (time: number) => void;
  onEnded: () => void;
}) {
  const ref = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (Math.abs(el.currentTime - time) > 0.05) {
      el.currentTime = time;
    }
  }, [time]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (playing) {
      void el.play().catch(() => {});
    } else {
      el.pause();
    }
  }, [playing]);

  const className =
    cropSide === "right"
      ? "dual-preview-video dual-preview-video-right"
      : cropSide === "left"
        ? "dual-preview-video dual-preview-video-left"
        : "dual-preview-video";

  return (
    <video
      ref={ref}
      className={className}
      src={convertFileSrc(src)}
      muted
      playsInline
      onTimeUpdate={(e) => onTimeUpdate(e.currentTarget.currentTime)}
      onEnded={onEnded}
    />
  );
}

export function DualPreview(props: DualPreviewProps) {
  const {
    mode = "import",
    layout,
    fps,
    parallelPath,
    overheadPath,
    sidePath,
    playheadFrame,
    onPlayheadFrameChange,
    matchStartFrame,
    matchEndFrame,
    onMatchStartFrameChange,
    onMatchEndFrameChange,
    sourceLastFrame,
    playbackStopFrame,
    playing,
    onPlayingChange,
  } = props;

  const stopFrame = playbackStopFrame ?? matchEndFrame;
  const playheadTime = frameToTime(playheadFrame, fps);
  const endStopTime = frameToTime(stopFrame + 1, fps);

  useEffect(() => {
    if (!playing) return;
    const id = window.setInterval(() => {
      const nextFrame = playheadFrame + 1;
      if (nextFrame > stopFrame) {
        onPlayingChange(false);
        onPlayheadFrameChange(stopFrame);
        return;
      }
      onPlayheadFrameChange(nextFrame);
    }, 1000 / fps);
    return () => window.clearInterval(id);
  }, [
    fps,
    stopFrame,
    onPlayheadFrameChange,
    onPlayingChange,
    playheadFrame,
    playing,
  ]);

  const overheadSrc =
    layout === "parallel" ? parallelPath : overheadPath;
  const sideSrc = layout === "parallel" ? parallelPath : sidePath;

  if (!overheadSrc || !sideSrc) {
    return (
      <p className="muted">映像を選ぶと並べプレビューが表示されます。</p>
    );
  }

  return (
    <div className="dual-preview">
      <div className="dual-preview-screens">
        <div className="dual-preview-pane">
          <span className="dual-preview-label">見下ろし</span>
          <PreviewVideo
            src={overheadSrc}
            cropSide={layout === "parallel" ? "left" : undefined}
            time={playheadTime}
            playing={playing}
            onTimeUpdate={(t) => {
              if (playing && t >= endStopTime) {
                onPlayingChange(false);
              }
            }}
            onEnded={() => onPlayingChange(false)}
          />
        </div>
        <div className="dual-preview-pane">
          <span className="dual-preview-label">横</span>
          <PreviewVideo
            src={sideSrc}
            cropSide={layout === "parallel" ? "right" : undefined}
            time={playheadTime}
            playing={playing}
            onTimeUpdate={() => {}}
            onEnded={() => onPlayingChange(false)}
          />
        </div>
      </div>

      <div className="dual-preview-controls">
        <label>
          いまのコマ
          <input
            type="range"
            min={0}
            max={Math.max(sourceLastFrame, matchEndFrame, playheadFrame)}
            value={playheadFrame}
            onChange={(e) => {
              onPlayingChange(false);
              onPlayheadFrameChange(Number(e.currentTarget.value));
            }}
          />
          <span>{playheadFrame}</span>
        </label>
        {mode === "import" ? (
          <div className="dual-preview-bound-row">
            <span>
              試合開始: {matchStartFrame}{" "}
              <button
                type="button"
                onClick={() =>
                  onMatchStartFrameChange?.(
                    clampImportStartFrame(
                      playheadFrame,
                      matchEndFrame,
                      sourceLastFrame,
                    ),
                  )
                }
              >
                いまのコマを開始に
              </button>
            </span>
            <span>
              試合終了: {matchEndFrame}{" "}
              <button
                type="button"
                onClick={() =>
                  onMatchEndFrameChange?.(
                    clampImportEndFrame(
                      matchStartFrame,
                      playheadFrame,
                      sourceLastFrame,
                    ),
                  )
                }
              >
                いまのコマを終了に
              </button>
            </span>
          </div>
        ) : (
          <p className="muted">
            フレーム {playheadFrame} / {matchEndFrame}
          </p>
        )}
        <div className="dual-preview-transport">
          <button
            type="button"
            onClick={() => onPlayingChange(!playing)}
          >
            {playing ? "一時停止" : "再生"}
          </button>
        </div>
      </div>
    </div>
  );
}
