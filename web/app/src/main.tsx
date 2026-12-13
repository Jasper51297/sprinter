/**
 * Entry point: open local storage, connect to the server's API, register the service worker, and
 * delete the data cache an earlier app version left behind.
 */
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App.tsx';
import { createHttp } from './engine/http.ts';
import { browserPasskeys } from './engine/passkey.ts';
import { createRemoteAccount, createRemoteAdmin } from './engine/remote-account.ts';
import { createRemoteEngine } from './engine/remote-engine.ts';
import { createRemoteOutcomes } from './engine/remote-outcomes.ts';
import { registerServiceWorker } from './pwa.ts';
import { openStore, type Store } from './storage/db.ts';
import { removeOldCaches } from './storage/old-caches.ts';
import './styles.css';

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
        latest search.
      </p>,
    );
    return;
  }
  void removeOldCaches();
  const http = createHttp();
  const passkeys = browserPasskeys();
  const updates = registerServiceWorker();
  root.render(
    <StrictMode>
      <App
        engine={createRemoteEngine(http)}
        outcomes={createRemoteOutcomes(http)}
        account={createRemoteAccount(http, passkeys)}
        admin={createRemoteAdmin(http)}
        store={store}
        updates={updates}
        passkeysSupported={passkeys.supported()}
      />
    </StrictMode>,
  );
}

void start();
