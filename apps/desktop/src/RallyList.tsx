import {
  formatRallyListRow,
  recomputeScores,
  type Rally,
} from "@vrc-volleyball/domain";

export type RallyListProps = {
  rallies: Rally[];
  selectedIndex: number | null;
  onSelect: (index: number) => void;
};

export function RallyList({ rallies, selectedIndex, onSelect }: RallyListProps) {
  const scores = recomputeScores(rallies);

  if (rallies.length === 0) {
    return (
      <section className="rally-list empty-rally-list" aria-label="ラリー一覧">
        <h2>ラリー一覧</h2>
        <p className="muted">提案がまだありません。位置取り完了後に自動で始まります。</p>
      </section>
    );
  }

  return (
    <section className="rally-list" aria-label="ラリー一覧">
      <h2>ラリー一覧</h2>
      <ol className="rally-list-items">
        {rallies.map((rally, index) => {
          const row = formatRallyListRow(
            index + 1,
            scores[index] ?? { left: 0, right: 0 },
            rally.outcome,
          );
          const selected = selectedIndex === index;
          return (
            <li key={rally.id}>
              <button
                type="button"
                className={selected ? "rally-row selected" : "rally-row"}
                onClick={() => onSelect(index)}
              >
                {rally.provisional ? (
                  <span className="badge badge-provisional">仮</span>
                ) : null}
                <span>{row}</span>
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
