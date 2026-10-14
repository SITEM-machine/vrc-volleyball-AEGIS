import {
  ballTrailFrameCount,
  isOnCourt,
  tacticsOverlayForFrame,
  type MatchFps,
  type Play,
  type TacticsFrameOverlay,
} from "@vrc-volleyball/domain";

export type TacticsBoardProps = {
  playheadFrame: number;
  fps: MatchFps;
  frames?: ReadonlyMap<number, TacticsFrameOverlay> | null;
  /** 選択中ラリーのプレー（0127: 触球フレームのみ印） */
  plays?: Play[];
};

/** 実コートは 18m×9m。ネットを縦に挟むと全体は横:縦 = 2:1、片側は 9m 四方。 */
const SIDE_W = 180;
const VIEW_H = SIDE_W;
const NET_W = 4;
const VIEW_W = SIDE_W * 2 + NET_W;

/** ADR 0014: 縦=ネットからの奥行き（1がネット）、横=ボード上下（1が上） */
function masToBoardPoint(
  side: "left" | "right",
  vertical: number,
  horizontal: number,
): { x: number; y: number } {
  const depth = (vertical - 1) / 17;
  const along = (horizontal - 1) / 17;
  const y = 8 + along * (VIEW_H - 16);
  if (side === "left") {
    const x = 8 + (1 - depth) * (SIDE_W - 16);
    return { x, y };
  }
  const x = SIDE_W + NET_W + 8 + depth * (SIDE_W - 16);
  return { x, y };
}

function SideCourt({ side }: { side: "left" | "right" }) {
  const x0 = side === "left" ? 0 : SIDE_W + NET_W;
  const attackX =
    side === "left"
      ? x0 + SIDE_W * (2 / 3)
      : x0 + SIDE_W * (1 / 3);

  return (
    <g>
      <rect
        x={x0}
        y={0}
        width={SIDE_W}
        height={VIEW_H}
        fill="#ea9630"
        stroke="#ffffff"
        strokeWidth={2}
      />
      <line
        x1={attackX}
        y1={0}
        x2={attackX}
        y2={VIEW_H}
        stroke="#ffffff"
        strokeWidth={1.5}
        strokeDasharray="6 4"
      />
      <text
        x={x0 + SIDE_W / 2}
        y={16}
        textAnchor="middle"
        fontSize={11}
        fill="#444"
      >
        {side === "left" ? "左" : "右"}
      </text>
    </g>
  );
}

function OverlayMarks({
  overlay,
  playMarks,
}: {
  overlay: TacticsFrameOverlay;
  playMarks: Play[];
}) {
  return (
    <g>
      {overlay.players.map((p) => {
        if (!p.mas || !isOnCourt(p.mas)) return null;
        const { x, y } = masToBoardPoint(p.side, p.mas.vertical, p.mas.horizontal);
        return (
          <g key={p.playerId}>
            <circle cx={x} cy={y} r={5} fill="#1a5fb4" />
            {p.displayName ? (
              <text x={x} y={y - 8} textAnchor="middle" fontSize={9} fill="#123">
                {p.displayName}
              </text>
            ) : null}
          </g>
        );
      })}
      {playMarks.map((play) => {
        if (!play.contactMas || !isOnCourt(play.contactMas)) return null;
        const { x, y } = masToBoardPoint(
          play.contactMas.side,
          play.contactMas.vertical,
          play.contactMas.horizontal,
        );
        return (
          <circle
            key={`${play.kind}-${play.playerId}`}
            cx={x}
            cy={y}
            r={7}
            fill="none"
            stroke="#c01c28"
            strokeWidth={2}
          />
        );
      })}
      {overlay.ball?.mas && isOnCourt(overlay.ball.mas) ? (
        (() => {
          const { x, y } = masToBoardPoint(
            overlay.ball!.mas!.side,
            overlay.ball!.mas!.vertical,
            overlay.ball!.mas!.horizontal,
          );
          return (
            <circle cx={x} cy={y} r={4} fill="#e5a000" stroke="#1c3d5a" strokeWidth={1} />
          );
        })()
      ) : null}
    </g>
  );
}

function BallTrail({
  frames,
  playheadFrame,
  trailLength,
}: {
  frames: ReadonlyMap<number, TacticsFrameOverlay>;
  playheadFrame: number;
  trailLength: number;
}) {
  const points: Array<{ x: number; y: number }> = [];
  for (let f = playheadFrame - trailLength + 1; f <= playheadFrame; f++) {
    const overlay = frames.get(f);
    const mas = overlay?.ball?.mas;
    if (!mas || !isOnCourt(mas)) continue;
    points.push(masToBoardPoint(mas.side, mas.vertical, mas.horizontal));
  }
  if (points.length < 2) return null;
  const d = points
    .map((p, i) => `${i === 0 ? "M" : "L"} ${p.x} ${p.y}`)
    .join(" ");
  return (
    <path
      d={d}
      fill="none"
      stroke="#e5a000"
      strokeWidth={2}
      strokeLinecap="round"
      opacity={0.75}
    />
  );
}

/** ADR 0121, 0122, 0128–0130, 0127 */
export function TacticsBoard({
  playheadFrame,
  fps,
  frames,
  plays = [],
}: TacticsBoardProps) {
  const overlay = tacticsOverlayForFrame(frames, playheadFrame);
  const trailLen = ballTrailFrameCount(fps);
  const playMarks = plays.filter((p) => p.frame === playheadFrame);

  return (
    <div className="tactics-board-wrap">
      <span className="tactics-board-title">作戦ボード</span>
      <svg
        className="tactics-board"
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        role="img"
        aria-label="作戦ボード"
      >
        <SideCourt side="left" />
        <rect
          x={SIDE_W}
          y={0}
          width={NET_W}
          height={VIEW_H}
          fill="#ffffff"
        />
        <SideCourt side="right" />
        {frames && frames.size > 0 ? (
          <BallTrail
            frames={frames}
            playheadFrame={playheadFrame}
            trailLength={trailLen}
          />
        ) : null}
        {overlay ? <OverlayMarks overlay={overlay} playMarks={playMarks} /> : null}
      </svg>
      <p className="muted tactics-board-frame">フレーム {playheadFrame}</p>
    </div>
  );
}
