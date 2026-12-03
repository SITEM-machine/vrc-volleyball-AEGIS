import { playKindLabel, type Rally } from "@vrc-volleyball/domain";

export type RallyDetailProps = {
  rally: Rally | null;
  rallyNumber: number | null;
  onPrev: () => void;
  onNext: () => void;
  hasPrev: boolean;
  hasNext: boolean;
};

export function RallyDetail({
  rally,
  rallyNumber,
  onPrev,
  onNext,
  hasPrev,
  hasNext,
}: RallyDetailProps) {
  if (!rally || rallyNumber == null) {
    return (
      <section className="rally-detail" aria-label="ラリー詳細">
        <h2>ラリー詳細</h2>
        <p className="muted">一覧からラユーザーを選ぶと、プレーと作戦ボードがこのラリーに合わせます。</p>
      </section>
    );
  }

  return (
    <section className="rally-detail" aria-label="ラリー詳細">
      <div className="rally-detail-header">
        <h2>ラリー {rallyNumber}</h2>
        <div className="rally-nav">
          <button type="button" disabled={!hasPrev} onClick={onPrev}>
            前のラリー
          </button>
          <button type="button" disabled={!hasNext} onClick={onNext}>
            次のラリー
          </button>
        </div>
      </div>
      <p className="muted">
        {rally.startFrame == null || rally.endFrame == null
          ? "映像の区間はありません（スコアが2点進んだときに補ったラリー）"
          : `フレーム ${rally.startFrame} 〜 ${rally.endFrame}`}
      </p>
      <ul className="play-list">
        {rally.plays.map((play) => (
          <li key={`${play.kind}-${play.frame}-${play.playerId}`}>
            {playKindLabel(play.kind)} — フレーム {play.frame}
          </li>
        ))}
      </ul>
    </section>
  );
}
