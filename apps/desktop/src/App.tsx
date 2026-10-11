import { useCallback, useEffect, useRef, useState } from "react";
import {
  buildMatchListFromDiscovered,
  type AppSettings,
  type MatchListItem,
} from "@vrc-volleyball/application";
import type { MatchListSortKey } from "@vrc-volleyball/domain";
import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import "./App.css";
import {
  bootstrapAnalysisQueue,
  runAnalysisTick,
  shutdownAnalysisQueue,
} from "./analysisCoordinator";
import { ImportPanel } from "./ImportPanel";
import { discoverMatchesTauri } from "./matchDiscovery";
import { loadAppSettings, saveAppSettings } from "./settingsStore";

const SORT_OPTIONS: { key: MatchListSortKey; label: string }[] = [
  { key: "importOrder", label: "取り込み順" },
  { key: "matchDateTime", label: "試合日時" },
  { key: "name", label: "名前順" },
  { key: "lastOpened", label: "最後に開いた順" },
];

const TICK_MS = 1_000;

function App() {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [items, setItems] = useState<MatchListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const discoveredRef = useRef<Awaited<ReturnType<typeof discoverMatchesTauri>>>(
    [],
  );
  const settingsRef = useRef<AppSettings | null>(null);
  settingsRef.current = settings;

  const applyList = useCallback(
    (discovered: Awaited<ReturnType<typeof discoverMatchesTauri>>, s: AppSettings) => {
      discoveredRef.current = discovered;
      setItems(buildMatchListFromDiscovered(discovered, s));
    },
    [],
  );

  const refresh = useCallback(
    async (current: AppSettings) => {
      const matchesDir = await invoke<string>("ensure_matches_root");
      const discovered = await discoverMatchesTauri(matchesDir);
      applyList(discovered, current);
      return discovered;
    },
    [applyList],
  );

  useEffect(() => {
    void (async () => {
      const loaded = await loadAppSettings();
      const discovered = await refresh(loaded);
      const boot = await bootstrapAnalysisQueue(discovered, loaded);
      setSettings(boot.settings);
      applyList(boot.discovered, boot.settings);
      setLoading(false);
    })();
  }, [applyList, refresh]);

  useEffect(() => {
    void getCurrentWindow().onCloseRequested(async (event) => {
      event.preventDefault();
      const s = settingsRef.current;
      if (s) {
        await shutdownAnalysisQueue(discoveredRef.current, s);
      }
      await getCurrentWindow().destroy();
    });
  }, []);

  useEffect(() => {
    if (loading) return;

    const id = window.setInterval(() => {
      void (async () => {
        const s = settingsRef.current;
        if (!s?.analysisActiveMatchId) return;
        const tick = await runAnalysisTick(discoveredRef.current, s);
        setSettings(tick.settings);
        applyList(tick.discovered, tick.settings);
      })();
    }, TICK_MS);

    return () => window.clearInterval(id);
  }, [loading, applyList]);

  async function onSortChange(key: MatchListSortKey) {
    if (!settings) return;
    const next = { ...settings, matchListSort: key };
    setSettings(next);
    await saveAppSettings(next);
    await refresh(next);
  }

  function onImported(
    discovered: Awaited<ReturnType<typeof discoverMatchesTauri>>,
    nextSettings: AppSettings,
  ) {
    setSettings(nextSettings);
    applyList(discovered, nextSettings);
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

      <ImportPanel settings={settings} onImported={onImported} />

      {items.length === 0 ? (
        <section className="empty">
          <p>まだ試合がありません。上のフォームから取り込んでください。</p>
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
                  <span className="badge badge-analysis">
                    {item.row.analysisLabel}
                  </span>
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
