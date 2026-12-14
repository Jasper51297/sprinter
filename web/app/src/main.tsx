/**
 * Entry point. Its first statement reads an invite or recovery link token from the address and
 * replaces the address with the link's route (`link.ts`), before storage, the service worker or
 * any request (the modules imported here make no request when loaded). Then: open local
 * storage, apply the language chosen in Settings, connect to the server's API, register the
 * service worker, and delete the data cache an earlier app version left behind.
 */
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { accountHolder, App } from './App.tsx';
import { broadcastAuthChannel } from './auth.tsx';
import { createHttp } from './engine/http.ts';
import { browserPasskeys } from './engine/passkey.ts';
import { createRemoteAccount, createRemoteAdmin } from './engine/remote-account.ts';
import { createRemoteEngine } from './engine/remote-engine.ts';
import { createRemoteOutcomes } from './engine/remote-outcomes.ts';
import { loadLanguage, t } from './i18n/index.ts';
import { captureLinks } from './link.ts';
import { registerServiceWorker } from './pwa.ts';
import { openStore, type Store } from './storage/db.ts';
import { removeOldCaches } from './storage/old-caches.ts';
import './styles.css';

const links = captureLinks(window);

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
    root.render(<p role="alert">{t('app.noStorage')}</p>);
    return;
  }
  // The language chosen in Settings, before the first screen is drawn.
  await loadLanguage(store);
  void removeOldCaches();
  const holder = accountHolder();
  const http = createHttp({ account: holder.get });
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
        links={links}
        channel={broadcastAuthChannel()}
        accountHolder={holder}
      />
    </StrictMode>,
  );
}

void start();
