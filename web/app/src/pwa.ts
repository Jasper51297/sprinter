/**
 * Service worker registration (vite-plugin-pwa / Workbox). The app shell is precached so the
 * app opens and searches offline. A new version never reloads the page by itself: the app shows
 * a button instead, so live mode is never interrupted.
 */
import { registerSW } from 'virtual:pwa-register';
import type { UpdateSignal } from './App.tsx';

export function registerServiceWorker(): UpdateSignal {
  let ready = false;
  const listeners = new Set<() => void>();
  const updateSW = registerSW({
    immediate: true,
    onNeedRefresh() {
      ready = true;
      listeners.forEach((l) => l());
    },
  });
  return {
    subscribe(onChange) {
      listeners.add(onChange);
      return () => listeners.delete(onChange);
    },
    ready: () => ready,
    apply: () => void updateSW(true),
  };
}
