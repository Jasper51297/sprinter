/** Entry point: open local storage, start the engine worker, register the service worker. */
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App.tsx';
import { startEngineWorker } from './engine/client.ts';
import { registerServiceWorker } from './pwa.ts';
import { openStore } from './storage/db.ts';
import './styles.css';

async function start(): Promise<void> {
  const container = document.getElementById('root');
  if (container === null) {
    return;
  }
  const root = createRoot(container);
  try {
    const store = await openStore();
    const engine = startEngineWorker();
    const updates = registerServiceWorker();
    root.render(
      <StrictMode>
        <App engine={engine} store={store} updates={updates} />
      </StrictMode>,
    );
  } catch {
    root.render(
      <p role="alert">
        Sprinter cannot store data in this browser (private mode?). It needs local storage to work
        offline.
      </p>,
    );
  }
}

void start();
