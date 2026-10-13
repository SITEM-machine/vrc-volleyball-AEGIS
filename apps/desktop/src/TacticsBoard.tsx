import {
  isOnCourt,
  tacticsOverlayForFrame,
  type TacticsFrameOverlay,
} from "@vrc-volleyball/domain";

export type TacticsBoardProps = {
  playheadFrame: number;
  frames?: ReadonlyMap<number, TacticsFrameOverlay> | null;
};

/** 実コートは 18m×9m。ネットを縦に挟むと全体は横:縦 = 2:1、片側は 9m 四方。 */
const SIDE_W = 180;
const VIEW_H = SIDE_W;
const NET_W = 4;
const VIEW_W = SIDE_W * 2 + NET_W;

function masToBoardPoint(
  side: "left" | "right",
  vertical: number,
  horizontal: number,
): { x: number; y: number } {
  const v = (vertical - 1) / 17;
  const h = (horizontal - 1) / 17;
  const y = 8 + v * (VIEW_H - 16);
  if (side === "left") {
    const x = 8 + (1 - h) * (SIDE_W - 16);
    return { x, y };
  }
  const x = SIDE_W + NET_W + 8 + h * (SIDE_W - 16);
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

function OverlayMarks({ overlay }: { overlay: TacticsFrameOverlay }) {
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

/** ADR 0121, 0122: コート枠は常時。配置はフレームデータがあるときだけ */
export function TacticsBoard({ playheadFrame, frames }: TacticsBoardProps) {
  const overlay = tacticsOverlayForFrame(frames, playheadFrame);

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
        {overlay ? <OverlayMarks overlay={overlay} /> : null}
      </svg>
      <p className="muted tactics-board-frame">フレーム {playheadFrame}</p>
    </div>
  );
}
