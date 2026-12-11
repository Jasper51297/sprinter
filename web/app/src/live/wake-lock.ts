/** Keep the screen on in live mode (Screen Wake Lock API), re-acquired when you come back. */
import { useEffect, useState } from 'react';

export type WakeLockStatus = 'active' | 'unsupported' | 'off';

export function useWakeLock(enabled: boolean): WakeLockStatus {
  const supported = typeof navigator !== 'undefined' && 'wakeLock' in navigator;
  const [active, setActive] = useState(false);
  useEffect(() => {
    if (!enabled || !supported) {
      return undefined;
    }
    let sentinel: WakeLockSentinel | null = null;
    let cancelled = false;
    const acquire = async (): Promise<void> => {
      try {
        const s = await navigator.wakeLock.request('screen');
        if (cancelled) {
          await s.release();
          return;
        }
        sentinel = s;
        setActive(true);
        s.addEventListener('release', () => setActive(false));
      } catch {
        setActive(false); // e.g. battery saver, or the page is hidden
      }
    };
    const onVisible = (): void => {
      if (document.visibilityState === 'visible' && (sentinel === null || sentinel.released)) {
        void acquire();
      }
    };
    void acquire();
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      cancelled = true;
      document.removeEventListener('visibilitychange', onVisible);
      void sentinel?.release();
    };
  }, [enabled, supported]);
  if (!supported) {
    return 'unsupported';
  }
  return active ? 'active' : 'off';
}
