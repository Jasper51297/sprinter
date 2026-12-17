/**
 * App-wide state of the signed-in screens: the server connection, the account and its profiles,
 * and the current search. Screens read it with `useApp()`.
 *
 * - The app fetches `/api/status`, then the station options, the account's profiles
 *   (`/api/profiles`) and its favourites (`/api/favourites`; a failure there leaves the rest
 *   working). When the server could not be reached at start, its first answer makes
 *   the app ask who is signed in. It fetches them again when you press "Try again", when a search answers
 *   from a different timetable snapshot, and when the phone comes back online after a failure,
 *   except after the server refused the request (signed out, locked out, another origin): those
 *   wait for "Try again".
 * - Profiles live on the server, with the account. Until they arrive the app shows the defaults;
 *   a search sends only the profile id, and the server plans with its stored profile.
 * - The latest search is kept on the phone (`lastSearch`) with the id of its account, and shown
 *   again only to that account; so are the stations of the latest searches (`recentStations`,
 *   `domain/recents.ts`). Signing out removes both. Before saving it the app asks the server who is signed in: when
 *   another tab changed the account meanwhile, nothing is saved and the app switches to it.
 * - After the first status in a session, outcomes an earlier app version kept on the phone are
 *   uploaded once, to the account this phone's claim created (`legacyOwner`). Any other account
 *   is asked first (`addLegacyOutcomes`; nothing moves unless its owner chooses to)
 *   (`domain/legacy-outcomes.ts`).
 */
import {
  SEARCH_LIMITS,
  type AccountView,
  type AuthState,
  type Favourite,
  type FavouriteView,
  type Itinerary,
  type MobilityProfile,
  type ProfileId,
  type ProfilesView,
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
import type {
  AccountApi,
  AdminApi,
  AppEngine,
  Epoch,
  OutcomeLog,
  RealtimeStatus,
} from './engine/api.ts';
import { ApiFailure, failureText, type FailureKind } from './engine/http.ts';
import type { Notice } from './auth.tsx';
import { t } from './i18n/index.ts';
import { useLocale } from './i18n/react.tsx';
import { checkSearchView } from './engine/remote-engine.ts';
import { legacyCount, uploadLegacyOutcomes, type LegacyState } from './domain/legacy-outcomes.ts';
import { loadRecents, saveRecents, withSearch } from './domain/recents.ts';
import {
  DEFAULT_PROFILE_ID,
  DEFAULT_PROFILES,
  isProfileId,
  PROFILE_ORDER,
  sanitizeProfiles,
  type ProfileSet,
} from './domain/profiles.ts';
import type { Store } from './storage/db.ts';
import { findOption, optionAt, optionKey } from './domain/identity.ts';
import { navigate, parseRoute, replaceRoute, type Group } from './routes.ts';

const NO_OPTIONS: readonly Itinerary[] = [];

/** What the server told the app, and whether it could be asked. */
export interface ServerState {
  /** The latest `/api/status`; null before the first answer. */
  readonly status: StatusView | null;
  /** Phone time when `status` arrived (its ages grow from there). */
  readonly statusAt: Epoch | null;
  /** The station picker's list, from `/api/station-options`. */
  readonly stations: readonly StationOption[];
  /** Why the latest attempt failed, in the active language; null when it worked. */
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
  readonly account: AccountApi;
  readonly admin: AdminApi;
  readonly store: Store;
  readonly now: () => Epoch;
  /** The signed-in account; null while the server cannot be reached. */
  readonly user: AccountView | null;
  /** The server's latest auth state (retention, session lengths); null while unreachable. */
  readonly authState: AuthState | null;
  readonly server: ServerState;
  readonly profiles: ProfileSet;
  readonly activeProfileId: ProfileId;
  /** True once the account's profiles came from the server. */
  readonly profilesLoaded: boolean;
  /** Why the latest profile change did not reach the server; null when it did. */
  readonly profilesError: string | null;
  readonly search: SearchView | null;
  /** Phone time when `search` arrived. */
  readonly searchAt: Epoch | null;
  /** The newest realtime status: of the latest search, or of the latest status answer. */
  readonly live: LiveNow | null;
  /** The bets of the current search, in the server's order (by departure, decision M17). */
  readonly ranked: readonly Itinerary[];
  /** The official-style options of the current search, in the server's order (by departure). */
  readonly baseline: readonly Itinerary[];
  /** Outcomes from an earlier app version on this phone (see legacy-outcomes.ts). */
  readonly legacy: LegacyState;
  /** Changes whenever outcomes were added to the server outside the History screen. */
  readonly outcomesVersion: number;
  /** The option on screen was not in the latest answer: the app went back to the results. */
  readonly selectionGone: boolean;
  /** Ids of the stations of this account's latest searches, newest first (on this phone). */
  readonly recentStations: readonly string[];
  /** The account's favourite journeys, in their order; null until they arrived. */
  readonly favourites: readonly FavouriteView[] | null;
  /** Why the favourites could not be loaded, in the active language; null when they could. */
  readonly favouritesError: string | null;
  /** Stores this list as the account's favourites (the whole list). Throws `ApiFailure`. */
  saveFavourites(list: readonly Favourite[]): Promise<void>;
  /** Search from `from` to `to`, leaving after or arriving by a time. */
  runSearch(from: string, to: string, time: SearchTime): Promise<void>;
  /** Ask the current search's question again (same stations, time and profile). */
  refreshSearch(): Promise<void>;
  /** Fetch the server's status, station options and profiles again. */
  refreshServer(): Promise<void>;
  /** Changes the profile new searches use; a failure shows in `profilesError`. */
  setActiveProfile(id: ProfileId): Promise<void>;
  /** Stores the profile on the server. Throws `ApiFailure`. */
  saveProfile(profile: MobilityProfile): Promise<void>;
  /** Stores the profile's defaults on the server. Throws `ApiFailure`. */
  resetProfile(id: ProfileId): Promise<void>;
  setLegacy(state: LegacyState): void;
  /** Move the outcomes an earlier version left on this phone to this account (you chose to). */
  addLegacyOutcomes(): Promise<void>;
  /** Ends the session on the server, forgets the latest search here. Throws `ApiFailure`. */
  signOut(): Promise<void>;
  /** After the account deleted itself: forget the latest search, show the sign-in screen. */
  accountDeleted(): Promise<void>;
  /** A live request found the session ended. */
  signedOut(): void;
  /** A request found the session belongs to another account (another tab). */
  accountChanged(): void;
}

/** When a search is for: leaving after a time, or arriving by one (decision D24). */
export type SearchTime = { readonly departAfter: Epoch } | { readonly arriveBy: Epoch };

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
  readonly search: SearchView | null;
  readonly searchAt: Epoch | null;
  readonly recents: readonly string[];
}

/** How the latest search is kept on the phone (`lastSearch`). */
interface SavedSearch {
  readonly view: SearchView;
  readonly receivedAt: Epoch;
  readonly accountId: string;
}

/** The saved search of `accountId`, when it has the current shape; anything else is dropped. */
function savedSearch(v: unknown, accountId: string | null): SavedSearch | null {
  if (typeof v !== 'object' || v === null || accountId === null) {
    return null;
  }
  const saved = v as Partial<Record<keyof SavedSearch, unknown>>;
  if (typeof saved.receivedAt !== 'number' || saved.accountId !== accountId) {
    return null;
  }
  try {
    return { view: checkSearchView(saved.view), receivedAt: saved.receivedAt, accountId };
  } catch {
    return null;
  }
}

/** The server state as held: the failure itself, written as text when drawn. */
interface HeldServer extends Omit<ServerState, 'error'> {
  readonly failure: unknown;
}

const NO_SERVER: HeldServer = {
  status: null,
  statusAt: null,
  stations: [],
  failure: null,
  errorKind: null,
  loading: false,
};

/** Failures after which the app does not ask again by itself (docs/security.md). */
const NO_AUTOMATIC_RETRY: ReadonlySet<FailureKind> = new Set([
  'signed-out',
  'refused',
  'locked-out',
  'forbidden',
]);

const kindOf = (e: unknown): FailureKind | null => (e instanceof ApiFailure ? e.kind : null);

/** The server's profiles as the app keeps them: one per id, in range, with their names. */
function profileSet(view: ProfilesView): { profiles: ProfileSet; active: ProfileId } {
  const byId = Object.fromEntries(view.profiles.map((p) => [p.id, p]));
  const sane = sanitizeProfiles(byId);
  const profiles = Object.fromEntries(
    PROFILE_ORDER.map((id) => [id, { ...sane[id], label: byId[id]?.label ?? sane[id].label }]),
  ) as Record<ProfileId, MobilityProfile>;
  return {
    profiles,
    active: isProfileId(view.active) ? view.active : DEFAULT_PROFILE_ID,
  };
}

export type LoadState =
  | { readonly kind: 'loading' }
  | { readonly kind: 'error'; readonly message: string }
  | { readonly kind: 'ready'; readonly value: AppValue };

export interface AppDeps {
  readonly engine: AppEngine;
  readonly outcomes: OutcomeLog;
  readonly account: AccountApi;
  readonly admin: AdminApi;
  readonly store: Store;
  readonly now: () => Epoch;
  readonly user: AccountView | null;
  readonly authState: AuthState | null;
  readonly signedOut: (notice?: Notice) => void;
  /** The server answered after it could not be reached at start: ask who is signed in. */
  readonly reconnected: () => void;
  /** A request found the session belongs to another account: ask who is signed in. */
  readonly accountChanged: () => void;
}

export function useAppState(deps: AppDeps): LoadState {
  const { engine, outcomes, account, admin, store, now, user, authState } = deps;
  const { signedOut, reconnected, accountChanged } = deps;
  const userId = user?.id ?? null;
  const locale = useLocale();
  const [local, setLocal] = useState<Local | null>(null);
  const [storageFailed, setStorageFailed] = useState(false);
  const [held, setServer] = useState<HeldServer>(NO_SERVER);
  const [profiles, setProfiles] = useState<ProfileSet>(DEFAULT_PROFILES);
  const [activeProfileId, setActiveProfileId] = useState<ProfileId>(DEFAULT_PROFILE_ID);
  const [profilesLoaded, setProfilesLoaded] = useState(false);
  /** Why the latest profile change did not reach the server (the error itself). */
  const [profilesFailure, setProfilesFailure] = useState<unknown>(null);
  const [legacy, setLegacy] = useState<LegacyState>({ kind: 'pending' });
  const [outcomesVersion, setOutcomesVersion] = useState(0);
  const [favourites, setFavourites] = useState<readonly FavouriteView[] | null>(null);
  const [selectionGone, setSelectionGone] = useState(false);
  const [favouritesFailure, setFavouritesFailure] = useState<unknown>(null);
  /** Counts refreshes, so an older answer never overwrites a newer one. */
  const generation = useRef(0);
  const uploading = useRef(false);
  /** The status answer the latest upload attempt followed. */
  const attempted = useRef<StatusView | null>(null);
  // Written in the active language whenever it is drawn.
  const server = useMemo(
    (): ServerState => ({
      status: held.status,
      statusAt: held.statusAt,
      stations: held.stations,
      error: held.failure === null ? null : failureText(held.failure),
      errorKind: held.errorKind,
      loading: held.loading,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the text follows the language
    [held, locale],
  );
  const profilesError =
    profilesFailure === null
      ? null
      : t('app.profileNotChanged', { reason: failureText(profilesFailure) });

  useEffect(() => {
    let cancelled = false;
    Promise.all([store.get('lastSearch'), loadRecents(store, userId)]).then(
      ([last, recents]) => {
        if (!cancelled) {
          const saved = savedSearch(last, userId);
          setLocal({ search: saved?.view ?? null, searchAt: saved?.receivedAt ?? null, recents });
        }
      },
      () => {
        if (!cancelled) {
          setStorageFailed(true);
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [store, userId]);

  const applyProfiles = useCallback((view: ProfilesView) => {
    const set = profileSet(view);
    setProfiles(set.profiles);
    setActiveProfileId(set.active);
    setProfilesLoaded(true);
    setProfilesFailure(null);
  }, []);

  /** Counts favourites loads, so an older answer never overwrites a newer one. */
  const favouritesLoad = useRef(0);
  // Favourites on their own: a failure here leaves the rest of the app working.
  const loadFavourites = useCallback(() => {
    const mine = ++favouritesLoad.current;
    account.favourites().then(
      (view) => {
        if (mine === favouritesLoad.current) {
          setFavourites(view.favourites);
          setFavouritesFailure(null);
        }
      },
      (e: unknown) => {
        if (mine === favouritesLoad.current) {
          setFavouritesFailure(e);
        }
      },
    );
  }, [account]);

  // A read limit (429) on the favourites: ask again once the server's Retry-After has passed.
  useEffect(() => {
    const failure = favouritesFailure;
    if (!(failure instanceof ApiFailure) || failure.kind !== 'rate-limited') {
      return undefined;
    }
    const waitS = Math.min(120, Math.max(1, failure.retryAfterS ?? 30));
    const timer = setTimeout(loadFavourites, waitS * 1000);
    return () => clearTimeout(timer);
  }, [favouritesFailure, loadFavourites]);

  const refreshServer = useCallback(async () => {
    const mine = ++generation.current;
    const current = (): boolean => mine === generation.current;
    setServer((s) => ({ ...s, loading: true }));
    let status: StatusView;
    try {
      status = await engine.status();
    } catch (e) {
      if (current()) {
        setServer((s) => ({ ...s, loading: false, failure: e, errorKind: kindOf(e) }));
      }
      return;
    }
    const statusAt = now();
    if (!current()) {
      return;
    }
    if (userId === null) {
      reconnected();
    }
    setServer((s) => ({ ...s, status, statusAt }));
    loadFavourites();
    try {
      const [stations, view] = await Promise.all([engine.stations(), account.profiles()]);
      if (current()) {
        applyProfiles(view);
        setServer({ status, statusAt, stations, failure: null, errorKind: null, loading: false });
      }
    } catch (e) {
      if (current()) {
        setServer((s) => ({ ...s, loading: false, failure: e, errorKind: kindOf(e) }));
      }
    }
  }, [engine, account, now, applyProfiles, userId, reconnected, loadFavourites]);

  // Ask the server once the phone's storage answered, and again for another account.
  const loaded = local !== null;
  useEffect(() => {
    if (loaded) {
      void refreshServer();
    }
  }, [loaded, userId, refreshServer]);

  // Back online after a failure: try again, unless the server refused the request.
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

  const moveLegacy = useCallback(
    () =>
      uploadLegacyOutcomes({ store, outcomes }).then((result) => {
        setLegacy(result);
        if ((result.kind === 'done' || result.kind === 'failed') && result.moved > 0) {
          setOutcomesVersion((v) => v + 1);
        }
      }),
    [store, outcomes],
  );

  // Outcomes an earlier version kept on the phone: once the server has answered, move them when
  // this account is the one they belong to, or else count them for the question. After a
  // failure, the next status answer (a retry) tries again.
  const status = server.status;
  useEffect(() => {
    if (
      status === null ||
      userId === null ||
      legacy.kind === 'done' ||
      legacy.kind === 'offer' ||
      uploading.current ||
      attempted.current === status
    ) {
      return;
    }
    attempted.current = status;
    uploading.current = true;
    const owner = store.get('legacyOwner').catch(() => null);
    void owner
      .then(async (id) => {
        if (id === userId) {
          await moveLegacy();
          return;
        }
        const count = await legacyCount(store);
        setLegacy(count === 0 ? { kind: 'done', moved: 0, kept: [] } : { kind: 'offer', count });
      })
      .finally(() => {
        uploading.current = false;
      });
  }, [status, userId, legacy.kind, store, moveLegacy]);

  const addLegacyOutcomes = useCallback(async () => {
    if (userId === null) {
      return;
    }
    await store.set('legacyOwner', userId);
    await moveLegacy();
  }, [store, userId, moveLegacy]);

  const snapshotId = server.status?.snapshotId ?? null;
  const searchWith = useCallback(
    async (request: SearchRequest) => {
      const view = await engine.search(request);
      const receivedAt = now();
      // The session cookie is shared with other tabs: make sure it is still this account's.
      const who = await account.state().catch(() => null);
      if (who !== null && who.account?.id !== userId) {
        accountChanged();
        return;
      }
      const recents = withSearch(local?.recents ?? [], request.from, request.to);
      const previous = local?.search ?? null;
      setLocal({ search: view, searchAt: receivedAt, recents });
      setSelectionGone(previous !== null && keepSelectedOption(previous, view) === 'gone');
      if (userId !== null && who !== null) {
        await store.set('lastSearch', {
          view,
          receivedAt,
          accountId: userId,
        } satisfies SavedSearch);
        await saveRecents(store, userId, recents).catch(() => undefined);
      }
      if (view.snapshotId !== snapshotId) {
        void refreshServer(); // a new timetable: new dates, ages and station list
      }
    },
    [engine, account, store, now, userId, snapshotId, refreshServer, accountChanged, local],
  );

  const runSearch = useCallback(
    async (from: string, to: string, time: SearchTime) => {
      await searchWith({
        from,
        to,
        ...('arriveBy' in time
          ? { arriveBy: time.arriveBy, windowS: SEARCH_LIMITS.defaultArriveByWindowS }
          : { departAfter: time.departAfter, windowS: SEARCH_LIMITS.defaultWindowS }),
        maxTransfers: SEARCH_LIMITS.defaultMaxTransfers,
        profileId: activeProfileId,
      });
    },
    [activeProfileId, searchWith],
  );

  const refreshSearch = useCallback(async () => {
    const query = local?.search?.query;
    if (query !== undefined) {
      await searchWith({
        from: query.from,
        to: query.to,
        ...(query.arriveBy !== null
          ? { arriveBy: query.arriveBy }
          : { departAfter: query.departAfter }),
        windowS: query.windowS,
        maxTransfers: query.maxTransfers,
        profileId: query.profile.id,
      });
    }
  }, [local, searchWith]);

  const setActiveProfile = useCallback(
    async (id: ProfileId) => {
      const previous = activeProfileId;
      setActiveProfileId(id); // at once; the server's answer confirms it, a refusal undoes it
      try {
        applyProfiles(await account.setActiveProfile(id));
      } catch (e) {
        setActiveProfileId(previous);
        setProfilesFailure(e);
      }
    },
    [account, activeProfileId, applyProfiles],
  );

  const saveAll = useCallback(
    async (next: ProfileSet) => {
      applyProfiles(await account.saveProfiles(PROFILE_ORDER.map((id) => next[id])));
    },
    [account, applyProfiles],
  );

  const saveProfile = useCallback(
    (profile: MobilityProfile) => saveAll({ ...profiles, [profile.id]: profile }),
    [profiles, saveAll],
  );

  const resetProfile = useCallback(
    (id: ProfileId) => saveAll({ ...profiles, [id]: DEFAULT_PROFILES[id] }),
    [profiles, saveAll],
  );

  const saveFavourites = useCallback(
    async (list: readonly Favourite[]) => {
      const view = await account.saveFavourites(list);
      setFavourites(view.favourites);
      setFavouritesFailure(null);
    },
    [account],
  );

  const forgetSearch = useCallback(async () => {
    setLocal({ search: null, searchAt: null, recents: [] });
    try {
      await Promise.all([store.remove('lastSearch'), store.remove('recentStations')]);
    } catch {
      // They stay on the phone, but are shown to this account only.
    }
  }, [store]);

  const signOut = useCallback(async () => {
    try {
      await account.signOut();
    } catch (e) {
      if (!(e instanceof ApiFailure) || e.kind !== 'signed-out') {
        throw e;
      }
    }
    await forgetSearch();
    navigate({ name: 'search' });
    signedOut(() => t('app.signedOutDone'));
  }, [account, forgetSearch, signedOut]);

  const accountDeleted = useCallback(async () => {
    await forgetSearch();
    navigate({ name: 'search' });
    signedOut(() => t('app.accountDeleted'));
  }, [forgetSearch, signedOut]);

  const liveSignedOut = useCallback(() => signedOut(), [signedOut]);

  const search = local?.search ?? null;
  const searchAt = local?.searchAt ?? null;
  const ranked = search?.result.aggressive ?? NO_OPTIONS;
  const baseline = search?.result.baseline ?? NO_OPTIONS;
  const live = useMemo((): LiveNow | null => {
    const { status, statusAt } = server;
    if (search !== null && searchAt !== null && (statusAt === null || searchAt >= statusAt)) {
      return { realtime: search.realtime, at: searchAt };
    }
    return status === null || statusAt === null
      ? null
      : { realtime: status.realtime, at: statusAt };
  }, [server, search, searchAt]);

  if (storageFailed) {
    return { kind: 'error', message: t('app.storageFailed') };
  }
  if (local === null) {
    return { kind: 'loading' };
  }
  return {
    kind: 'ready',
    value: {
      engine,
      outcomes,
      account,
      admin,
      store,
      now,
      user,
      authState,
      server,
      profiles,
      activeProfileId,
      profilesLoaded,
      profilesError,
      search,
      searchAt,
      live,
      ranked,
      baseline,
      legacy,
      outcomesVersion,
      selectionGone,
      recentStations: local.recents,
      favourites,
      favouritesError: favouritesFailure === null ? null : failureText(favouritesFailure),
      saveFavourites,
      runSearch,
      refreshSearch,
      refreshServer,
      setActiveProfile,
      saveProfile,
      resetProfile,
      setLegacy,
      addLegacyOutcomes,
      signOut,
      accountDeleted,
      signedOut: liveSignedOut,
      accountChanged,
    },
  };
}

/**
 * A screen showing one option (itinerary, transfer detail, live mode) keeps showing the same
 * option after a new answer, at its new place in the lists (`domain/identity.ts`). When the new
 * answer no longer has it, the app goes back to the results (which say so): it never shows
 * another option in its place.
 */
function keepSelectedOption(previous: SearchView, next: SearchView): 'kept' | 'gone' | 'none' {
  const route = parseRoute(window.location.hash);
  if (route.name !== 'itinerary' && route.name !== 'transfer' && route.name !== 'live') {
    return 'none';
  }
  const it = optionAt(previous, route.group, route.index);
  if (it === null) {
    return 'none';
  }
  const found = findOption(next, optionKey(it, previous.lookup), route.group);
  if (found === null) {
    replaceRoute({ name: 'results' });
    return 'gone';
  }
  if (found.group !== route.group || found.index !== route.index) {
    replaceRoute({ ...route, group: found.group, index: found.index });
  }
  return 'kept';
}

/** The itinerary a route points at, from the current search (in the server's order). */
export function pickItinerary(app: AppValue, group: Group, index: number): Itinerary | null {
  return (group === 'bet' ? app.ranked[index] : app.baseline[index]) ?? null;
}
