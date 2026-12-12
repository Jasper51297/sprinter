/**
 * Entry point: open local storage, connect to the server's API, register the service worker, and
 * delete the data cache an earlier app version left behind.
 */
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App.tsx';
import { createHttp } from './engine/http.ts';
import { createRemoteEngine } from './engine/remote-engine.ts';
import { createRemoteOutcomes } from './engine/remote-outcomes.ts';
import { registerServiceWorker } from './pwa.ts';
import { openStore, type Store } from './storage/db.ts';
import { removeOldCaches } from './storage/old-caches.ts';
import './styles.css';

/** The device token saved on this phone, read for every request. */
function savedToken(store: Store): () => Promise<string | null> {
  return async () => {
    const value = await store.get('deviceToken');
    return typeof value === 'string' && value !== '' ? value : null;
  };
}

async function start(): Promise<void> {
  const container = document.getElementById('root');
  if (container === null) {
    return;
  }
  const root = createRoot(container);
  let store: Store;
  try {
    store = await openStore();
  } catch {
    root.render(
      <p role="alert">
        Sprinter cannot store data in this browser (private mode?). It needs local storage for your
        device token and profiles.
      </p>,
    );
    return;
  }
  void removeOldCaches();
  const http = createHttp({ token: savedToken(store) });
  const updates = registerServiceWorker();
  root.render(
    <StrictMode>
      <App
        engine={createRemoteEngine(http)}
        outcomes={createRemoteOutcomes(http)}
        store={store}
        updates={updates}
      />
    </StrictMode>,
  );
}

void start();
