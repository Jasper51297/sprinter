/**
 * App-wide state: the engine, local storage, profiles, device token and the current search.
 * Screens read it with `useApp()`.
 */
import type { Itinerary, MobilityProfile, ProfileId, Query } from '@sprinter/engine';
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type {
  AppEngine,
  DataStatus,
  RealtimeStatus,
  SearchView,
  StationOption,
} from './engine/api.ts';
import {
  DEFAULT_PROFILE_ID,
  DEFAULT_PROFILES,
  isProfileId,
  sanitizeProfiles,
  type ProfileSet,
} from './domain/profiles.ts';
import { rankAggressive, sortBaseline, type RankedOptions } from './domain/ranking.ts';
import { PLANNED_REASON_TEXT } from './domain/realtime.ts';
import type { Epoch } from '@sprinter/engine';
import type { Store } from './storage/db.ts';
import type { Group } from './routes.ts';

/** Search defaults: departures in the next hour, at most 3 changes. */
export const SEARCH_WINDOW_S = 3600;
export const MAX_TRANSFERS = 3;

export interface AppValue {
  readonly engine: AppEngine;
  readonly store: Store;
  readonly now: () => Epoch;
  readonly status: DataStatus;
  readonly stations: readonly StationOption[];
  readonly profiles: ProfileSet;
  readonly activeProfileId: ProfileId;
  readonly token: string | null;
  readonly search: SearchView | null;
  /**
   * The realtime overlay as of the latest search in this session (shown in the header);
   * null until a search has asked for it.
   */
  readonly realtime: RealtimeStatus | null;
  readonly ranked: RankedOptions;
  readonly baseline: readonly Itinerary[];
  runSearch(from: string, to: string, departAfter: Epoch): Promise<void>;
  /** Run the current search again (same question) with fresh live data. */
  refreshSearch(): Promise<void>;
  setActiveProfile(id: ProfileId): Promise<void>;
  saveProfile(profile: MobilityProfile): Promise<void>;
  resetProfile(id: ProfileId): Promise<void>;
  saveToken(token: string | null): Promise<void>;
}

const AppContext = createContext<AppValue | null>(null);

export const AppProvider = AppContext.Provider;

export function useApp(): AppValue {
  const value = useContext(AppContext);
  if (value === null) {
    throw new Error('useApp() outside <AppProvider>');
  }
  return value;
}

interface Loaded {
  readonly status: DataStatus;
  readonly stations: readonly StationOption[];
  readonly profiles: ProfileSet;
  readonly activeProfileId: ProfileId;
  readonly token: string | null;
  readonly search: SearchView | null;
  readonly realtime: RealtimeStatus | null;
}

function isSearchView(v: unknown): v is Omit<SearchView, 'realtime'> {
  return (
    typeof v === 'object' &&
    v !== null &&
    'query' in v &&
    'result' in v &&
    'lookup' in v &&
    typeof (v as { result: unknown }).result === 'object'
  );
}

const isReason = (v: unknown): boolean =>
  typeof v === 'string' && Object.hasOwn(PLANNED_REASON_TEXT, v);

function isRealtimeStatus(v: unknown): v is RealtimeStatus {
  if (typeof v !== 'object' || v === null) {
    return false;
  }
  const r = v as Record<string, unknown>;
  return r['kind'] === 'live'
    ? typeof r['asOf'] === 'number' &&
        typeof r['ageS'] === 'number' &&
        (r['notRefreshed'] === null || isReason(r['notRefreshed']))
    : r['kind'] === 'planned' && isReason(r['reason']);
}

/** The saved last search; results saved before realtime existed used planned times only. */
function savedSearch(v: unknown): SearchView | null {
  if (!isSearchView(v)) {
    return null;
  }
  const realtime = (v as { realtime?: unknown }).realtime;
  return isRealtimeStatus(realtime)
    ? (v as SearchView)
    : { ...v, realtime: { kind: 'planned', reason: 'not-requested' } };
}

export type LoadState =
  | { readonly kind: 'loading' }
  | { readonly kind: 'error'; readonly message: string }
  | { readonly kind: 'ready'; readonly value: AppValue };

export function useAppState(engine: AppEngine, store: Store, now: () => Epoch): LoadState {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [status, stations, profiles, active, token, last] = await Promise.all([
        engine.status(),
        engine.stations(),
        store.get('profiles'),
        store.get('activeProfile'),
        store.get('deviceToken'),
        store.get('lastSearch'),
      ]);
      if (!cancelled) {
        setLoaded({
          status,
          stations,
          profiles: sanitizeProfiles(profiles),
          activeProfileId: isProfileId(active) ? active : DEFAULT_PROFILE_ID,
          token: typeof token === 'string' && token !== '' ? token : null,
          search: savedSearch(last),
          realtime: null,
        });
      }
    })().catch(() => {
      if (!cancelled) {
        setError('Sprinter could not start its engine or open its storage on this phone.');
      }
    });
    return () => {
      cancelled = true;
    };
  }, [engine, store]);

  const update = useCallback((patch: Partial<Loaded>) => {
    setLoaded((prev) => (prev === null ? prev : { ...prev, ...patch }));
  }, []);

  /** Every search passes the clock, so the worker can judge (and refresh) the live data. */
  const searchWith = useCallback(
    async (query: Query) => {
      const view = await engine.search(query, { now: now() });
      update({ search: view, realtime: view.realtime });
      await store.set('lastSearch', view);
    },
    [engine, store, now, update],
  );

  const runSearch = useCallback(
    async (from: string, to: string, departAfter: Epoch) => {
      if (loaded === null) {
        return;
      }
      await searchWith({
        from,
        to,
        departAfter,
        windowS: SEARCH_WINDOW_S,
        profile: loaded.profiles[loaded.activeProfileId],
        maxTransfers: MAX_TRANSFERS,
      });
    },
    [loaded, searchWith],
  );

  const refreshSearch = useCallback(async () => {
    const query = loaded?.search?.query;
    if (query !== undefined) {
      await searchWith(query);
    }
  }, [loaded, searchWith]);

  const setActiveProfile = useCallback(
    async (id: ProfileId) => {
      update({ activeProfileId: id });
      await store.set('activeProfile', id);
    },
    [store, update],
  );

  const saveProfile = useCallback(
    async (profile: MobilityProfile) => {
      if (loaded === null) {
        return;
      }
      const profiles = { ...loaded.profiles, [profile.id]: profile };
      update({ profiles });
      await store.set('profiles', profiles);
    },
    [store, loaded, update],
  );

  const resetProfile = useCallback(
    async (id: ProfileId) => {
      if (loaded === null) {
        return;
      }
      const profiles = { ...loaded.profiles, [id]: DEFAULT_PROFILES[id] };
      update({ profiles });
      await store.set('profiles', profiles);
    },
    [store, loaded, update],
  );

  const saveToken = useCallback(
    async (token: string | null) => {
      // Store first: the screen says "saved" only once the token is on the phone.
      if (token === null) {
        await store.remove('deviceToken');
      } else {
        await store.set('deviceToken', token);
      }
      update({ token });
    },
    [store, update],
  );

  const search = loaded?.search ?? null;
  const ranked = useMemo(
    () =>
      search === null
        ? { ranked: [], hiddenByFloor: 0 }
        : rankAggressive(search.result.aggressive, search.query.profile.confidenceFloor),
    [search],
  );
  const baseline = useMemo(
    () => (search === null ? [] : sortBaseline(search.result.baseline)),
    [search],
  );

  if (error !== null) {
    return { kind: 'error', message: error };
  }
  if (loaded === null) {
    return { kind: 'loading' };
  }
  return {
    kind: 'ready',
    value: {
      engine,
      store,
      now,
      ...loaded,
      ranked,
      baseline,
      runSearch,
      refreshSearch,
      setActiveProfile,
      saveProfile,
      resetProfile,
      saveToken,
    },
  };
}

/** The itinerary a route points at, from the current (ranked) search. */
export function pickItinerary(app: AppValue, group: Group, index: number): Itinerary | null {
  return (group === 'bet' ? app.ranked.ranked[index] : app.baseline[index]) ?? null;
}
