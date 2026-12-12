/**
 * App-wide state: the server connection, local storage, profiles, device token and the current
 * search. Screens read it with `useApp()`.
 *
 * - Without a device token the app asks the server nothing; the screens that need the server
 *   ask for the token instead.
 * - With one, the app fetches `/api/status` and then the station options. It fetches them again
 *   when a token is saved, when you press "Try again", when a search answers from a different
 *   timetable snapshot, and when the phone comes back online after a failure, except after the
 *   server refused the token (401) or locked this client out (429): those wait for a new token or
 *   "Try again", so a wrong token never adds failed attempts by itself.
 * - After the first status in a session, outcomes an earlier app version kept on the phone are
 *   uploaded once (`domain/legacy-outcomes.ts`).
 */
import {
  SEARCH_LIMITS,
  type Itinerary,
  type MobilityProfile,
  type ProfileId,
  type SearchRequest,
  type SearchView,
  type StationOption,
  type StatusView,
} from '@sprinter/contracts';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import type { AppEngine, Epoch, OutcomeLog, RealtimeStatus } from './engine/api.ts';
import { ApiFailure, failureText, type FailureKind } from './engine/http.ts';
import { checkSearchView } from './engine/remote-engine.ts';
import { uploadLegacyOutcomes, type LegacyState } from './domain/legacy-outcomes.ts';
import {
  DEFAULT_PROFILE_ID,
  DEFAULT_PROFILES,
  isProfileId,
  sanitizeProfiles,
  type ProfileSet,
} from './domain/profiles.ts';
import { rankAggressive, sortBaseline } from './domain/ranking.ts';
import type { Store } from './storage/db.ts';
import type { Group } from './routes.ts';

/** What the server told the app, and whether it could be asked. */
export interface ServerState {
  /** The latest `/api/status`; null before the first answer. */
  readonly status: StatusView | null;
  /** Phone time when `status` arrived (its ages grow from there). */
  readonly statusAt: Epoch | null;
  /** The station picker's list, from `/api/station-options`. */
  readonly stations: readonly StationOption[];
  /** Why the latest attempt failed; null when it worked. */
  readonly error: string | null;
  /** What kind of failure `error` is; null when there is none. */
  readonly errorKind: FailureKind | null;
  readonly loading: boolean;
}

/** Realtime status to show in the header, and the phone time it arrived. */
export interface LiveNow {
  readonly realtime: RealtimeStatus;
  readonly at: Epoch;
}

export interface AppValue {
  readonly engine: AppEngine;
  readonly outcomes: OutcomeLog;
  readonly store: Store;
  readonly now: () => Epoch;
  readonly server: ServerState;
  readonly profiles: ProfileSet;
  readonly activeProfileId: ProfileId;
  readonly token: string | null;
  readonly search: SearchView | null;
  /** Phone time when `search` arrived. */
  readonly searchAt: Epoch | null;
  /** The newest realtime status: of the latest search, or of the latest status answer. */
  readonly live: LiveNow | null;
  /** The bets of the current search, ranked (decision M3). */
  readonly ranked: readonly Itinerary[];
  readonly baseline: readonly Itinerary[];
  /** Outcomes from an earlier app version on this phone (see legacy-outcomes.ts). */
  readonly legacy: LegacyState;
  /** Changes whenever outcomes were added to the server outside the History screen. */
  readonly outcomesVersion: number;
  runSearch(from: string, to: string, departAfter: Epoch): Promise<void>;
  /** Ask the current search's question again (same stations, time and profile). */
  refreshSearch(): Promise<void>;
  /** Fetch the server's status and station options again. */
  refreshServer(): Promise<void>;
  setActiveProfile(id: ProfileId): Promise<void>;
  saveProfile(profile: MobilityProfile): Promise<void>;
  resetProfile(id: ProfileId): Promise<void>;
  saveToken(token: string | null): Promise<void>;
  setLegacy(state: LegacyState): void;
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

interface Local {
  readonly profiles: ProfileSet;
  readonly activeProfileId: ProfileId;
  readonly token: string | null;
  readonly search: SearchView | null;
  readonly searchAt: Epoch | null;
}

/** How the latest search is kept on the phone (`lastSearch`). */
interface SavedSearch {
  readonly view: SearchView;
  readonly receivedAt: Epoch;
}

/** The saved search, when it has the current shape; anything else is dropped. */
function savedSearch(v: unknown): SavedSearch | null {
  if (typeof v !== 'object' || v === null) {
    return null;
  }
  const { view, receivedAt } = v as Partial<Record<keyof SavedSearch, unknown>>;
  if (typeof receivedAt !== 'number') {
    return null;
  }
  try {
    return { view: checkSearchView(view), receivedAt };
  } catch {
    return null;
  }
}

const NO_SERVER: ServerState = {
  status: null,
  statusAt: null,
  stations: [],
  error: null,
  errorKind: null,
  loading: false,
};

/** Failures after which the app does not ask again by itself (docs/security.md). */
const NO_AUTOMATIC_RETRY: ReadonlySet<FailureKind> = new Set([
  'refused',
  'locked-out',
  'forbidden',
  'no-token',
]);

const kindOf = (e: unknown): FailureKind | null => (e instanceof ApiFailure ? e.kind : null);

export type LoadState =
  | { readonly kind: 'loading' }
  | { readonly kind: 'error'; readonly message: string }
  | { readonly kind: 'ready'; readonly value: AppValue };

export function useAppState(
  engine: AppEngine,
  outcomes: OutcomeLog,
  store: Store,
  now: () => Epoch,
): LoadState {
  const [local, setLocal] = useState<Local | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [server, setServer] = useState<ServerState>(NO_SERVER);
  const [legacy, setLegacy] = useState<LegacyState>({ kind: 'pending' });
  const [outcomesVersion, setOutcomesVersion] = useState(0);
  /** Counts refreshes, so an older answer never overwrites a newer one. */
  const generation = useRef(0);
  const uploading = useRef(false);
  /** The status answer the latest upload attempt followed. */
  const attempted = useRef<StatusView | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [profiles, active, token, last] = await Promise.all([
        store.get('profiles'),
        store.get('activeProfile'),
        store.get('deviceToken'),
        store.get('lastSearch'),
      ]);
      const saved = savedSearch(last);
      if (!cancelled) {
        setLocal({
          profiles: sanitizeProfiles(profiles),
          activeProfileId: isProfileId(active) ? active : DEFAULT_PROFILE_ID,
          token: typeof token === 'string' && token !== '' ? token : null,
          search: saved?.view ?? null,
          searchAt: saved?.receivedAt ?? null,
        });
      }
    })().catch(() => {
      if (!cancelled) {
        setError('Sprinter could not open its storage on this phone.');
      }
    });
    return () => {
      cancelled = true;
    };
  }, [store]);

  const token = local?.token ?? null;
  const hasToken = token !== null;

  const refreshServer = useCallback(async () => {
    const mine = ++generation.current;
    const current = (): boolean => mine === generation.current;
    if (!hasToken) {
      setServer(NO_SERVER);
      return;
    }
    setServer((s) => ({ ...s, loading: true }));
    let status: StatusView;
    try {
      status = await engine.status();
    } catch (e) {
      if (current()) {
        setServer((s) => ({ ...s, loading: false, error: failureText(e), errorKind: kindOf(e) }));
      }
      return;
    }
    const statusAt = now();
    if (!current()) {
      return;
    }
    setServer((s) => ({ ...s, status, statusAt }));
    try {
      const stations = await engine.stations();
      if (current()) {
        setServer({ status, statusAt, stations, error: null, errorKind: null, loading: false });
      }
    } catch (e) {
      if (current()) {
        setServer((s) => ({ ...s, loading: false, error: failureText(e), errorKind: kindOf(e) }));
      }
    }
  }, [engine, now, hasToken]);

  // Ask the server once the token is known, and again whenever it changes.
  const loaded = local !== null;
  useEffect(() => {
    if (loaded) {
      void refreshServer();
    }
  }, [loaded, token, refreshServer]);

  // Back online after a failure: try again, unless the server refused the token.
  const failed =
    server.error !== null &&
    (server.errorKind === null || !NO_AUTOMATIC_RETRY.has(server.errorKind));
  useEffect(() => {
    if (!failed || typeof window === 'undefined') {
      return undefined;
    }
    const retry = (): void => void refreshServer();
    window.addEventListener('online', retry);
    return () => window.removeEventListener('online', retry);
  }, [failed, refreshServer]);

  // Outcomes an earlier version kept on the phone: upload once the server has answered. After a
  // failure, the next status answer (a retry, a new token) tries again.
  const status = server.status;
  useEffect(() => {
    if (
      status === null ||
      !hasToken ||
      legacy.kind === 'done' ||
      uploading.current ||
      attempted.current === status
    ) {
      return;
    }
    attempted.current = status;
    uploading.current = true;
    void uploadLegacyOutcomes({ store, outcomes })
      .then((result) => {
        setLegacy(result);
        if (result.kind !== 'pending' && result.moved > 0) {
          setOutcomesVersion((v) => v + 1);
        }
      })
      .finally(() => {
        uploading.current = false;
      });
  }, [status, hasToken, legacy.kind, store, outcomes]);

  const update = useCallback((patch: Partial<Local>) => {
    setLocal((prev) => (prev === null ? prev : { ...prev, ...patch }));
  }, []);

  const snapshotId = server.status?.snapshotId ?? null;
  const searchWith = useCallback(
    async (request: SearchRequest) => {
      const view = await engine.search(request);
      const receivedAt = now();
      update({ search: view, searchAt: receivedAt });
      await store.set('lastSearch', { view, receivedAt } satisfies SavedSearch);
      if (view.snapshotId !== snapshotId) {
        void refreshServer(); // a new timetable: new dates, ages and station list
      }
    },
    [engine, store, now, update, snapshotId, refreshServer],
  );

  const runSearch = useCallback(
    async (from: string, to: string, departAfter: Epoch) => {
      if (local === null) {
        return;
      }
      await searchWith({
        from,
        to,
        departAfter,
        windowS: SEARCH_LIMITS.defaultWindowS,
        maxTransfers: SEARCH_LIMITS.defaultMaxTransfers,
        profile: local.profiles[local.activeProfileId],
      });
    },
    [local, searchWith],
  );

  const refreshSearch = useCallback(async () => {
    const query = local?.search?.query;
    if (query !== undefined) {
      await searchWith({
        from: query.from,
        to: query.to,
        departAfter: query.departAfter,
        windowS: query.windowS,
        maxTransfers: query.maxTransfers,
        profile: query.profile,
      });
    }
  }, [local, searchWith]);

  const setActiveProfile = useCallback(
    async (id: ProfileId) => {
      update({ activeProfileId: id });
      await store.set('activeProfile', id);
    },
    [store, update],
  );

  const saveProfile = useCallback(
    async (profile: MobilityProfile) => {
      if (local === null) {
        return;
      }
      const profiles = { ...local.profiles, [profile.id]: profile };
      update({ profiles });
      await store.set('profiles', profiles);
    },
    [store, local, update],
  );

  const resetProfile = useCallback(
    async (id: ProfileId) => {
      if (local === null) {
        return;
      }
      const profiles = { ...local.profiles, [id]: DEFAULT_PROFILES[id] };
      update({ profiles });
      await store.set('profiles', profiles);
    },
    [store, local, update],
  );

  const saveToken = useCallback(
    async (value: string | null) => {
      // Store first: requests read the token from storage, and the screen says "saved" only
      // once it is on the phone. Changing the token asks the server again (see above).
      if (value === null) {
        await store.remove('deviceToken');
      } else {
        await store.set('deviceToken', value);
      }
      update({ token: value });
      if (value !== null && token === value) {
        void refreshServer(); // the same token again: the effect above does not run
      }
    },
    [store, update, token, refreshServer],
  );

  const search = local?.search ?? null;
  const searchAt = local?.searchAt ?? null;
  const ranked = useMemo(
    () => (search === null ? [] : rankAggressive(search.result.aggressive)),
    [search],
  );
  const baseline = useMemo(
    () => (search === null ? [] : sortBaseline(search.result.baseline)),
    [search],
  );
  const live = useMemo((): LiveNow | null => {
    const { status, statusAt } = server;
    if (search !== null && searchAt !== null && (statusAt === null || searchAt >= statusAt)) {
      return { realtime: search.realtime, at: searchAt };
    }
    return status === null || statusAt === null
      ? null
      : { realtime: status.realtime, at: statusAt };
  }, [server, search, searchAt]);

  if (error !== null) {
    return { kind: 'error', message: error };
  }
  if (local === null) {
    return { kind: 'loading' };
  }
  return {
    kind: 'ready',
    value: {
      engine,
      outcomes,
      store,
      now,
      server,
      ...local,
      live,
      ranked,
      baseline,
      legacy,
      outcomesVersion,
      runSearch,
      refreshSearch,
      refreshServer,
      setActiveProfile,
      saveProfile,
      resetProfile,
      saveToken,
      setLegacy,
    },
  };
}

/** The itinerary a route points at, from the current (ranked) search. */
export function pickItinerary(app: AppValue, group: Group, index: number): Itinerary | null {
  return (group === 'bet' ? app.ranked[index] : app.baseline[index]) ?? null;
}
