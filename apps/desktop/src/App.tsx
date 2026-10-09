import { useCallback, useEffect, useState } from "react";
import {
  buildMatchListFromDiscovered,
  type AppSettings,
  type MatchListItem,
} from "@vrc-volleyball/application";
import type { MatchListSortKey } from "@vrc-volleyball/domain";
import { invoke } from "@tauri-apps/api/core";
import "./App.css";
import { discoverMatchesTauri } from "./matchDiscovery";
import { loadAppSettings, saveAppSettings } from "./settingsStore";

const SORT_OPTIONS: { key: MatchListSortKey; label: string }[] = [
  { key: "importOrder", label: "取り込み順" },
  { key: "matchDateTime", label: "試合日時" },
  { key: "name", label: "名前順" },
  { key: "lastOpened", label: "最後に開いた順" },
];

function App() {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [items, setItems] = useState<MatchListItem[]>([]);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async (current: AppSettings) => {
    const matchesDir = await invoke<string>("ensure_matches_root");
    const discovered = await discoverMatchesTauri(matchesDir);
    setItems(buildMatchListFromDiscovered(discovered, current));
  }, []);

  useEffect(() => {
    void (async () => {
      const loaded = await loadAppSettings();
      setSettings(loaded);
      await refresh(loaded);
      setLoading(false);
    })();
  }, [refresh]);

  async function onSortChange(key: MatchListSortKey) {
    if (!settings) return;
    const next = { ...settings, matchListSort: key };
    setSettings(next);
    await saveAppSettings(next);
    await refresh(next);
  }

  if (loading || !settings) {
    return (
      <main className="app">
        <p className="muted">読み込み中…</p>
      </main>
    );
  }

  return (
    <main className="app">
      <header className="header">
        <h1>試合一覧</h1>
        <label className="sort">
          並び
          <select
            value={settings.matchListSort}
            onChange={(e) =>
              void onSortChange(e.currentTarget.value as MatchListSortKey)
            }
          >
            {SORT_OPTIONS.map((o) => (
              <option key={o.key} value={o.key}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
      </header>

      {items.length === 0 ? (
        <section className="empty">
          <p>まだ試合がありません。</p>
          <p>新しい試合を取り込んでください。（取り込み画面は次の実装予定）</p>
        </section>
      ) : (
        <ul className="match-list">
          {items.map((item) => (
            <li key={item.id} className="match-row">
              <div className="match-main">
                <span className="match-name">{item.row.name}</span>
                {item.row.dateTimeText ? (
                  <span className="match-dt">{item.row.dateTimeText}</span>
                ) : null}
              </div>
              <div className="match-badges">
                {item.row.incomplete ? (
                  <span className="badge badge-warn">欠け</span>
                ) : null}
                {item.row.analysisLabel ? (
                  <span className="badge">{item.row.analysisLabel}</span>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}

export default App;
