/** The app shell: header with the server's data ages, the current screen, bottom navigation. */
import { useSyncExternalStore } from 'react';
import { AttributionFooter } from './components/AttributionFooter.tsx';
import { BottomNav } from './components/BottomNav.tsx';
import { DataAge } from './components/DataAge.tsx';
import type { AppEngine, Epoch, OutcomeLog } from './engine/api.ts';
import { nowEpoch } from './domain/time.ts';
import { useRoute, type Route } from './routes.ts';
import { HistoryScreen } from './screens/HistoryScreen.tsx';
import { ItineraryScreen } from './screens/ItineraryScreen.tsx';
import { LiveScreen } from './screens/LiveScreen.tsx';
import { ProfilesScreen } from './screens/ProfilesScreen.tsx';
import { ResultsScreen } from './screens/ResultsScreen.tsx';
import { SearchScreen } from './screens/SearchScreen.tsx';
import { SettingsScreen } from './screens/SettingsScreen.tsx';
import { TransferScreen } from './screens/TransferScreen.tsx';
import { AppProvider, useAppState } from './state.tsx';
import type { Store } from './storage/db.ts';

/** "A new version is ready" signal from the service worker (see pwa.ts). */
export interface UpdateSignal {
  subscribe(onChange: () => void): () => void;
  ready(): boolean;
  apply(): void;
}

const NO_UPDATES: UpdateSignal = {
  subscribe: () => () => undefined,
  ready: () => false,
  apply: () => undefined,
};

function Screen(props: { route: Route; updateReady: boolean; onUpdate: () => void }) {
  const r = props.route;
  switch (r.name) {
    case 'search':
      return <SearchScreen />;
    case 'results':
      return <ResultsScreen />;
    case 'itinerary':
      return <ItineraryScreen group={r.group} index={r.index} />;
    case 'transfer':
      return <TransferScreen group={r.group} index={r.index} leg={r.leg} />;
    case 'live':
      return <LiveScreen group={r.group} index={r.index} leg={r.leg} />;
    case 'history':
      return <HistoryScreen />;
    case 'profiles':
      return <ProfilesScreen />;
    case 'settings':
      return <SettingsScreen updateReady={props.updateReady} onUpdate={props.onUpdate} />;
  }
}

export function App(props: {
  readonly engine: AppEngine;
  readonly outcomes: OutcomeLog;
  readonly store: Store;
  readonly now?: () => Epoch;
  readonly updates?: UpdateSignal;
}) {
  const now = props.now ?? nowEpoch;
  const updates = props.updates ?? NO_UPDATES;
  const updateReady = useSyncExternalStore(updates.subscribe, updates.ready);
  const route = useRoute();
  const state = useAppState(props.engine, props.outcomes, props.store, now, __APP_VERSION__);

  if (state.kind !== 'ready') {
    return (
      <div className="shell">
        <main className="main">
          {state.kind === 'loading' ? (
            <p role="status">Starting Sprinter…</p>
          ) : (
            <p role="alert">{state.message}</p>
          )}
        </main>
      </div>
    );
  }
  const app = state.value;
  const live = route.name === 'live';
  return (
    <AppProvider value={app}>
      <div className={live ? 'shell shell-live' : 'shell'}>
        {!live && (
          <header className="app-header">
            <h1>Sprinter</h1>
            <DataAge app={app} now={now()} />
            {updateReady && (
              <button type="button" className="button subtle update" onClick={updates.apply}>
                New version ready: reload
              </button>
            )}
          </header>
        )}
        <main id="main" className={live ? 'main main-live' : 'main'}>
          <Screen route={route} updateReady={updateReady} onUpdate={updates.apply} />
          {!live && <AttributionFooter />}
        </main>
        {!live && <BottomNav current={route} />}
      </div>
    </AppProvider>
  );
}
