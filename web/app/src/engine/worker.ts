/**
 * Engine Web Worker: keeps routing off the UI thread so the screen never freezes.
 * The UI talks to it through comlink (client.ts); the API is AppEngine (api.ts).
 */
import { expose } from 'comlink';
import type { AppEngine } from './api.ts';
import { createAppEngine } from './select-engine.ts';

const ready = createAppEngine(Math.floor(Date.now() / 1000));

const api: AppEngine = {
  status: async () => (await ready).status(),
  stations: async () => (await ready).stations(),
  search: async (query, options) => (await ready).search(query, options),
  reestimate: async (request) => (await ready).reestimate(request),
};

expose(api);
