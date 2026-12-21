/**
 * App-wide state of the signed-in screens: the server connection, the account and its profiles,
 * and the current search. Screens read it with `useApp()`.
 *
 * - The app fetches `/api/status`, then the station options, the account's profiles
 *   (`/api/profiles`) and settings (`/api/account/settings`), and its favourites
 *   (`/api/favourites`; a failure there leaves the rest working). When the server could not be reached at start, its first answer makes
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
 * - A search's results are pages (decision M20, `domain/pages.ts`): the answer to the question,
 *   then one answer per press of "Earlier" or "Later", at most `MAX_PAGES` in all. The lists
 *   merge them; each option keeps the answer it came from. Refreshing asks again the questions
 *   of the pages that still hold an option leaving at or after now (`toRefresh`), one page
 *   after another, and replaces those together once all answered (a failure keeps them all).
 *   A refresh refused for its rate (429) stops refreshing by itself (`autoRefreshStopped`)
 *   until a refresh works again or a new search is made.
 * - The account's settings (`/api/account/settings`) arrive with the profiles: whether it saw the
 *   first-run walkthrough, and the modes it leaves out (decision D34). Every search sends the
 *   timetable's other modes; the station picker offers only stations a chosen mode serves.
 * - After the first status in a session, outcomes an earlier app version kept on the phone are
 *   uploaded once, to the account this phone's claim created (`legacyOwner`). Any other account
 *   is asked first (`addLegacyOutcomes`; nothing moves unless its owner chooses to)
 *   (`domain/legacy-outcomes.ts`).
 */
import {
  SEARCH_LIMITS,
  type AccountSettings,
  type AccountSettingsUpdate,
  type AccountView,
  type AuthState,
  type DepartureWindow,
  type Favourite,
  type FavouriteView,
  type MobilityProfile,
  type Mode,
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
import { findOption, optionKey } from './domain/identity.ts';
import {
  addedBy,
  answeredAt,
  chosenModes,
  cutByClock,
  MAX_PAGES,
  mergePages,
  optionIn,
  pageRequest,
  pagesFull,
  requestOf,
  toRefresh,
  withPage,
  type Direction,
  type Merged,
  type Option,
  type Page,
} from './domain/pages.ts';
import { navigate, parseRoute, replaceRoute, type Group } from './routes.ts';

const NO_PAGES: readonly Page[] = [];
const NO_MODES: readonly Mode[] = [];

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
  /** The answer to the question asked (the first page): its stations, time and profile. */
  readonly search: SearchView | null;
  /** The answers of the current search: the first, then those "Earlier" and "Later" added. */
  readonly pages: readonly Page[];
  /** Phone time when the oldest of the pages a refresh asks again arrived (`answeredAt`): the
   * options still to leave are at least this fresh. */
  readonly searchAt: Epoch | null;
  /** A refresh was refused for its rate (429): nothing refreshes by itself until a refresh
   * works again or a new search is made. */
  readonly autoRefreshStopped: boolean;
  /** The newest realtime status: of the latest answer, or of the latest status answer. */
  readonly live: LiveNow | null;
  /** The bets of every page, in departure order (decision M17), each once (decision M20). */
  readonly ranked: readonly Option[];
  /** The official-style options of every page, in departure order, each once. */
  readonly baseline: readonly Option[];
  /** The account's app settings; null until they arrived with the server's state. */
  readonly settings: AccountSettings | null;
  /** The modes the account leaves out of its searches (decision D34). */
  readonly excludedModes: readonly Mode[];
  /** The modes searches use: the timetable's, without those left out (all of them when that
   * would leave none). */
  readonly chosenModes: readonly Mode[];
  /** The station picker's list: the stations a chosen mode serves. */
  readonly searchableStations: readonly StationOption[];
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
  /** Ask the current search's questions again (same stations, times, profile and modes), of
   * the pages that still hold an option ahead (`toRefresh`). Throws `ApiFailure`. */
  refreshSearch(): Promise<void>;
  /** Adds the hour before or after the departures shown (decision M20); nothing once the
   * search holds `MAX_PAGES` pages. Throws `ApiFailure`. */
  addPage(direction: Direction): Promise<PageAdded>;
  /** Stores the settings the update names (the others keep their values). Throws. */
  saveSettings(update: AccountSettingsUpdate): Promise<void>;
  /** Stores the modes the account leaves out. Throws `ApiFailure`. */
  setExcludedModes(modes: readonly Mode[]): Promise<void>;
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

/** What one press of "Earlier" or "Later" found. */
export interface PageAdded {
  /** Options the lists did not hold yet. */
  readonly added: number;
  /** The departures the new answer searched; null without a window. */
  readonly window: DepartureWindow | null;
  /** The server's clock cut the window's start: nothing earlier can still be taken. */
  readonly cut: boolean;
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
  readonly pages: readonly Page[];
  readonly recents: readonly string[];
}

/** How the latest search is kept on the phone (`lastSearch`). */
interface SavedSearch {
  readonly pages: readonly Page[];
  readonly accountId: string;
}

/** A saved page, when it has the current shape; null otherwise. */
function savedPage(v: unknown): Page | null {
  if (typeof v !== 'object' || v === null) {
    return null;
  }
  const page = v as Partial<Record<keyof Page, unknown>>;
  if (typeof page.receivedAt !== 'number') {
    return null;
  }
  try {
    return { view: checkSearchView(page.view), receivedAt: page.receivedAt };
  } catch {
    return null;
  }
}

/**
 * The saved pages of `accountId`; anything else is dropped (a page that fails its check drops
 * the whole search). A search an earlier app version saved (one `view` and `receivedAt`) is one
 * page.
 */
function savedPages(v: unknown, accountId: string | null): readonly Page[] {
  if (typeof v !== 'object' || v === null || accountId === null) {
    return NO_PAGES;
  }
  const saved = v as Record<string, unknown>;
  if (saved['accountId'] !== accountId) {
    return NO_PAGES;
  }
  const raw: readonly unknown[] = Array.isArray(saved['pages']) ? saved['pages'] : [saved];
  const pages = raw.slice(0, MAX_PAGES).map(savedPage);
  return pages.length > 0 && pages.every((p) => p !== null) ? (pages as Page[]) : NO_PAGES;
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
  const [settings, setSettings] = useState<AccountSettings | null>(null);
  const [selectionGone, setSelectionGone] = useState(false);
  const [autoRefreshStopped, setAutoRefreshStopped] = useState(false);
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
          setLocal({ pages: savedPages(last, userId), recents });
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
      const [stations, view, stored] = await Promise.all([
        engine.stations(),
        account.profiles(),
        account.settings(),
      ]);
      if (current()) {
        applyProfiles(view);
        setSettings(stored);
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
  /** The pages as last committed, for answers that arrive while others are under way. */
  const pagesNow = useRef<readonly Page[]>(NO_PAGES);
  pagesNow.current = local?.pages ?? NO_PAGES;
  const recentsNow = useRef<readonly string[]>([]);
  recentsNow.current = local?.recents ?? [];
  /** Counts new questions: an answer to an earlier question is not committed. */
  const question = useRef(0);

  /**
   * Shows `pages` (and `recents`), keeps the option on screen selected, and saves them on the
   * phone; asks for the server's state again when a new answer (`answered`) comes from another
   * timetable. False when the session turned out to be another account's (nothing is shown).
   */
  const commit = useCallback(
    async (
      pages: readonly Page[],
      recents: readonly string[],
      answered: readonly Page[],
    ): Promise<boolean> => {
      // The session cookie is shared with other tabs: make sure it is still this account's.
      const who = await account.state().catch(() => null);
      if (who !== null && who.account?.id !== userId) {
        accountChanged();
        return false;
      }
      const previous = mergePages(pagesNow.current);
      pagesNow.current = pages;
      setLocal({ pages, recents });
      setSelectionGone(keepSelectedOption(previous, mergePages(pages)) === 'gone');
      if (userId !== null && who !== null) {
        await store.set('lastSearch', { pages, accountId: userId } satisfies SavedSearch);
        await saveRecents(store, userId, recents).catch(() => undefined);
      }
      if (answered.some((p) => p.view.snapshotId !== snapshotId)) {
        void refreshServer(); // a new timetable: new dates, ages and station list
      }
      return true;
    },
    [account, store, userId, snapshotId, refreshServer, accountChanged],
  );

  const searchWith = useCallback(
    async (request: SearchRequest) => {
      const mine = ++question.current;
      const view = await engine.search(request);
      if (mine !== question.current) {
        return;
      }
      const recents = withSearch(recentsNow.current, request.from, request.to);
      const page: Page = { view, receivedAt: now() };
      if (await commit([page], recents, [page])) {
        setAutoRefreshStopped(false);
      }
    },
    [engine, now, commit],
  );

  const timetableModes = server.status?.timetable.modes ?? NO_MODES;
  const excludedModes = settings?.excludedModes ?? NO_MODES;
  const chosen = useMemo(() => {
    const kept = timetableModes.filter((m) => !excludedModes.includes(m));
    return kept.length > 0 ? kept : timetableModes;
  }, [timetableModes, excludedModes]);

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
        modes: chosenModes(chosen),
      });
    },
    [activeProfileId, searchWith, chosen],
  );

  const refreshSearch = useCallback(async () => {
    const mine = question.current;
    const fresh = new Map<Page, Page>();
    try {
      // One page after another: each is one search request (the server's limits count each).
      for (const page of toRefresh(pagesNow.current, now())) {
        const view = await engine.search(requestOf(page.view));
        fresh.set(page, { view, receivedAt: now() });
      }
    } catch (e) {
      if (e instanceof ApiFailure && e.kind === 'rate-limited' && mine === question.current) {
        setAutoRefreshStopped(true);
      }
      throw e;
    }
    if (mine !== question.current || fresh.size === 0) {
      return;
    }
    if (
      await commit(
        pagesNow.current.map((p) => fresh.get(p) ?? p),
        recentsNow.current,
        [...fresh.values()],
      )
    ) {
      setAutoRefreshStopped(false);
    }
  }, [engine, now, commit]);

  const addPage = useCallback(
    async (direction: Direction): Promise<PageAdded> => {
      const mine = question.current;
      const request = pagesFull(pagesNow.current) ? null : pageRequest(pagesNow.current, direction);
      if (request === null) {
        return { added: 0, window: null, cut: false };
      }
      const view = await engine.search(request);
      const page: Page = { view, receivedAt: now() };
      const before = mergePages(pagesNow.current);
      const pages = withPage(pagesNow.current, page);
      if (pages === null) {
        return { added: 0, window: null, cut: false };
      }
      const outcome: PageAdded = {
        added: addedBy(before, mergePages(pages)),
        window: view.result.window,
        cut: cutByClock(view),
      };
      if (mine === question.current) {
        await commit(pages, recentsNow.current, [page]);
      }
      return outcome;
    },
    [engine, now, commit],
  );

  const saveSettings = useCallback(
    async (update: AccountSettingsUpdate) => {
      setSettings(await account.saveSettings(update));
    },
    [account],
  );

  const setExcludedModes = useCallback(
    (modes: readonly Mode[]) => saveSettings({ excludedModes: [...modes] }),
    [saveSettings],
  );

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
    question.current += 1;
    setLocal({ pages: NO_PAGES, recents: [] });
    setAutoRefreshStopped(false);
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

  const pages = local?.pages ?? NO_PAGES;
  const search = pages[0]?.view ?? null;
  const searchAt = answeredAt(pages, now());
  const merged = useMemo(() => mergePages(pages), [pages]);
  const live = useMemo((): LiveNow | null => {
    const { status, statusAt } = server;
    const newest = pages.reduce<Page | null>(
      (n, p) => (n === null || p.receivedAt >= n.receivedAt ? p : n),
      null,
    );
    if (newest !== null && (statusAt === null || newest.receivedAt >= statusAt)) {
      return { realtime: newest.view.realtime, at: newest.receivedAt };
    }
    return status === null || statusAt === null
      ? null
      : { realtime: status.realtime, at: statusAt };
  }, [server, pages]);
  const searchableStations = useMemo(
    () => server.stations.filter((s) => s.modes.some((m) => chosen.includes(m))),
    [server.stations, chosen],
  );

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
      pages,
      searchAt,
      autoRefreshStopped,
      live,
      ranked: merged.bets,
      baseline: merged.official,
      settings,
      excludedModes,
      chosenModes: chosen,
      searchableStations,
      legacy,
      outcomesVersion,
      selectionGone,
      recentStations: local.recents,
      favourites,
      favouritesError: favouritesFailure === null ? null : failureText(favouritesFailure),
      saveFavourites,
      runSearch,
      refreshSearch,
      addPage,
      saveSettings,
      setExcludedModes,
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
function keepSelectedOption(previous: Merged, next: Merged): 'kept' | 'gone' | 'none' {
  const route = parseRoute(window.location.hash);
  if (route.name !== 'itinerary' && route.name !== 'transfer' && route.name !== 'live') {
    return 'none';
  }
  const shown = optionIn(previous, route.group, route.index);
  if (shown === null) {
    return 'none';
  }
  const found = findOption(next, optionKey(shown.it, shown.view.lookup), route.group);
  if (found === null) {
    replaceRoute({ name: 'results' });
    return 'gone';
  }
  if (found.group !== route.group || found.index !== route.index) {
    replaceRoute({ ...route, group: found.group, index: found.index });
  }
  return 'kept';
}

/** The option a route points at, with the answer it came from; null when there is none. */
export function pickOption(app: AppValue, group: Group, index: number): Option | null {
  return (group === 'bet' ? app.ranked[index] : app.baseline[index]) ?? null;
}
