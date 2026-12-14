/**
 * The one-time iPhone hint: in Safari on an iPhone or iPad, while Sprinter is not opened from
 * the Home Screen, a short note says how to add it there. "Got it" hides it for good on this
 * phone (IndexedDB key `installHint`); nothing is sent anywhere.
 */
import { useEffect, useState } from 'react';
import { t } from '../i18n/index.ts';
import type { Store } from '../storage/db.ts';

/** True in Safari on iOS or iPadOS when the app is not running from the Home Screen. */
export function iosSafariNotInstalled(
  nav: Pick<Navigator, 'userAgent' | 'maxTouchPoints'> & { readonly standalone?: boolean },
  standaloneDisplay: boolean,
): boolean {
  const ua = nav.userAgent;
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && nav.maxTouchPoints > 1);
  const safari = /Safari\//.test(ua) && !/CriOS|FxiOS|EdgiOS|OPiOS|GSA\/|DuckDuckGo/.test(ua);
  return ios && safari && nav.standalone !== true && !standaloneDisplay;
}

/** The check for this browser. */
export function browserOffersInstall(): boolean {
  if (typeof navigator === 'undefined' || typeof window === 'undefined') {
    return false;
  }
  const standalone =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(display-mode: standalone)').matches;
  return iosSafariNotInstalled(navigator, standalone);
}

export function InstallHint(props: { readonly store: Store; readonly offer: () => boolean }) {
  const { store, offer } = props;
  const [shown, setShown] = useState(false);
  useEffect(() => {
    if (!offer()) {
      return undefined;
    }
    let cancelled = false;
    store.get('installHint').then(
      (dismissed) => {
        if (!cancelled && dismissed !== true) {
          setShown(true);
        }
      },
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
  }, [store, offer]);
  if (!shown) {
    return null;
  }
  return (
    <aside className="install-hint" aria-labelledby="install-hint-title">
      <p id="install-hint-title">
        <strong>{t('install.title')}</strong>
      </p>
      <p>{t('install.text')}</p>
      <button
        type="button"
        className="button subtle"
        onClick={() => {
          setShown(false);
          store.set('installHint', true).catch(() => undefined);
        }}
      >
        {t('install.dismiss')}
      </button>
    </aside>
  );
}
