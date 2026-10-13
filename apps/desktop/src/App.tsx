import { useCallback, useEffect, useRef, useState } from "react";
import {
  buildMatchListFromDiscovered,
  DEFAULT_APP_SETTINGS,
  recordMatchOpened,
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
import { MatchReview } from "./MatchReview";
import { discoverMatchesTauri } from "./matchDiscovery";
import { loadAppSettings, saveAppSettings } from "./settingsStore";
import type { DiscoveredMatch } from "@vrc-volleyball/infrastructure";

const SORT_OPTIONS: { key: MatchListSortKey; label: string }[] = [
  { key: "importOrder", label: "取り込み順" },
  { key: "matchDateTime", label: "試合日時" },
  { key: "name", label: "名前順" },
  { key: "lastOpened", label: "最後に開いた順" },
];

const TICK_MS = 1_000;

type AppScreen =
  | { kind: "list" }
  | { kind: "review"; matchId: string };

function App() {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [items, setItems] = useState<MatchListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [screen, setScreen] = useState<AppScreen>({ kind: "list" });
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
    let cancelled = false;
    void (async () => {
      let loaded: AppSettings | null = null;
      try {
        loaded = await loadAppSettings();
        const discovered = await refresh(loaded);
        const boot = await bootstrapAnalysisQueue(discovered, loaded);
        if (cancelled) return;
        setSettings(boot.settings);
        applyList(boot.discovered, boot.settings);
        setBootError(null);
      } catch (error) {
        if (cancelled) return;
        setSettings(loaded ?? { ...DEFAULT_APP_SETTINGS });
        setBootError(error instanceof Error ? error.message : String(error));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [applyList, refresh]);

  useEffect(() => {
    let unlisten: (() => void) | undefined;
    void (async () => {
      try {
        unlisten = await getCurrentWindow().onCloseRequested(async (event) => {
          event.preventDefault();
          const s = settingsRef.current;
          if (s) {
            await shutdownAnalysisQueue(discoveredRef.current, s);
          }
          await getCurrentWindow().destroy();
        });
      } catch {
        // ブラウザ単体の確認ではウィンドウ API が無い
      }
    })();
    return () => {
      unlisten?.();
    };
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

  async function openMatch(matchId: string) {
    if (!settings) return;
    const openedAt = Date.now();
    const next = recordMatchOpened(settings, matchId, openedAt);
    setSettings(next);
    await saveAppSettings(next);
    await refresh(next);
    setScreen({ kind: "review", matchId });
  }

  function matchForReview(): DiscoveredMatch | null {
    if (screen.kind !== "review") return null;
    return (
      discoveredRef.current.find((d) => d.folderPath === screen.matchId) ??
      null
    );
  }

  if (loading || !settings) {
    return (
      <main className="app">
        <p className="muted">読み込み中…</p>
      </main>
    );
  }

  const reviewMatch = matchForReview();

  if (screen.kind === "review" && reviewMatch) {
    return (
      <main className="app app-wide">
        <MatchReview
          match={reviewMatch}
          settings={settings}
          onSettingsChange={setSettings}
          onClose={() => setScreen({ kind: "list" })}
          onDeleted={(discovered, nextSettings) => {
            setSettings(nextSettings);
            applyList(discovered, nextSettings);
            setScreen({ kind: "list" });
          }}
          refreshDiscovered={() => refresh(settings)}
          onAnalysisUpdated={(discovered, nextSettings) => {
            setSettings(nextSettings);
            applyList(discovered, nextSettings);
          }}
        />
      </main>
    );
  }

  if (screen.kind === "review" && !reviewMatch) {
    return (
      <main className="app">
        <p className="muted">試合が見つかりませんでした。</p>
        <button type="button" onClick={() => setScreen({ kind: "list" })}>
          一覧に戻る
        </button>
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

      {bootError ? (
        <p className="boot-error" role="alert">
          起動中に保存できませんでした。{bootError}
        </p>
      ) : null}

      <ImportPanel settings={settings} onImported={onImported} />

      {items.length === 0 ? (
        <section className="empty">
          <p>まだ試合がありません。上のフォームから取り込んでください。</p>
        </section>
      ) : (
        <ul className="match-list">
          {items.map((item) => (
            <li key={item.id} className="match-row">
              <button
                type="button"
                className="match-open"
                onClick={() => void openMatch(item.id)}
              >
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
              </button>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}

export default App;
