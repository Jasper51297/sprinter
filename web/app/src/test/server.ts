/**
 * Stand-ins for the server in screen tests: an `AppEngine` that answers with the recorded
 * sample search, an `OutcomeLog` in memory with the server's rules (404 for unknown ids,
 * imports add only new ids), and accounts in memory (`memoryAccounts`: sessions, step-up,
 * passkeys, profiles, the claim, admin). They record what they were asked.
 */
import {
  OUTCOME_LIMITS,
  FAVOURITE_LIMITS,
  type AccountEvent,
  type AccountSettings,
  type AccountSettingsUpdate,
  type AdminAccount,
  type AuditEntry,
  type AuthState,
  type OperatorTexts,
  type CalibrationSettings,
  type CalibrationView,
  type CoachRequest,
  type CoachView,
  type Favourite,
  type FavouriteView,
  type LinkCreated,
  type LinkView,
  type MobilityProfile,
  type Mode,
  type OutcomeExport,
  type PasskeyView,
  type ProfilesView,
  type ReestimateRequest,
  type SearchRequest,
  type SearchView,
  type SessionView,
  type SignUpSettings,
  type SignUpView,
  type BulkAction,
  type StationOption,
  type StatusView,
  type StoredOutcome,
  type TransferEstimate,
} from '@sprinter/contracts';
import type { AccountApi, AdminApi, AppEngine, ClaimProfiles, OutcomeLog } from '../engine/api.ts';
import { ApiFailure, signedOutText } from '../engine/http.ts';
import { DEFAULT_PROFILES, PROFILE_ORDER, type ProfileSet } from '../domain/profiles.ts';
import {
  SAMPLE,
  SAMPLE_ARRIVE_BY,
  SAMPLE_NOW,
  SAMPLE_STATUS,
  STATIONS,
  TOKEN,
} from './fixtures.ts';

export interface FixtureEngine extends AppEngine {
  readonly searches: SearchRequest[];
  readonly reestimates: ReestimateRequest[];
  readonly coaches: CoachRequest[];
  statusCalls: number;
  /** Set to make the next calls fail. */
  failure: ApiFailure | null;
}

export interface FixtureOptions {
  readonly status?: StatusView;
  readonly stations?: readonly StationOption[];
  /** The answer to the n-th search (0-based); default: the sample, with the request's query. */
  readonly view?: (request: SearchRequest, n: number) => SearchView;
  readonly reestimate?: (request: ReestimateRequest) => Promise<TransferEstimate | null>;
  /** Coach advice; default: 503 `not-configured`, as a server without an NS key answers. */
  readonly coach?: (request: CoachRequest) => Promise<CoachView>;
}

/** The earlier departures the server searches when a request names none (decision M17). */
export const DEFAULT_EARLIER_S = 1800;

/** The server's answer to coach advice without an NS key. */
export const NOT_CONFIGURED = (): ApiFailure =>
  new ApiFailure('unavailable', 'not configured', 503, 'not-configured');

/** The sample's answer to `request` (the arrive-by sample for an `arriveBy` request): its
 * results, with the query that was asked and the stored profile `request.profileId` names (the
 * defaults unless `profiles` says otherwise). */
export function sampleFor(
  request: SearchRequest,
  base?: SearchView,
  profiles: ProfileSet = DEFAULT_PROFILES,
): SearchView {
  const arriveBy = request.arriveBy ?? null;
  const view = base ?? (arriveBy === null ? SAMPLE : SAMPLE_ARRIVE_BY);
  return {
    ...view,
    deadline: arriveBy,
    query: {
      ...view.query,
      from: request.from,
      to: request.to,
      departAfter: arriveBy === null ? (request.departAfter ?? null) : null,
      arriveBy,
      windowS: request.windowS ?? view.query.windowS,
      maxTransfers: request.maxTransfers ?? view.query.maxTransfers,
      profile: profiles[request.profileId],
      // As the server: leaving after, 30 min of earlier departures unless the request names
      // them (decision M17); the modes the request chose (decision D34).
      earlierS: arriveBy === null ? (request.earlierS ?? DEFAULT_EARLIER_S) : 0,
      modes: request.modes ?? null,
    },
  };
}

export function fixtureEngine(options: FixtureOptions = {}): FixtureEngine {
  const engine: FixtureEngine = {
    searches: [],
    reestimates: [],
    coaches: [],
    statusCalls: 0,
    failure: null,
    async status() {
      engine.statusCalls += 1;
      if (engine.failure !== null) {
        throw engine.failure;
      }
      return options.status ?? SAMPLE_STATUS;
    },
    async stations() {
      if (engine.failure !== null) {
        throw engine.failure;
      }
      return options.stations ?? STATIONS;
    },
    async search(request) {
      engine.searches.push(request);
      if (engine.failure !== null) {
        throw engine.failure;
      }
      const view = options.view ?? ((r: SearchRequest) => sampleFor(r));
      return view(request, engine.searches.length - 1);
    },
    async reestimate(request) {
      engine.reestimates.push(request);
      if (engine.failure !== null) {
        throw engine.failure;
      }
      return options.reestimate === undefined ? null : options.reestimate(request);
    },
    async coach(request) {
      engine.coaches.push(request);
      if (options.coach === undefined) {
        throw NOT_CONFIGURED();
      }
      return options.coach(request);
    },
  };
  return engine;
}

export interface MemoryOutcomes extends OutcomeLog {
  readonly items: Map<string, StoredOutcome>;
  readonly imports: string[];
  /** Set to make the next calls fail. */
  failure: ApiFailure | null;
  /** What `/api/calibration` answers; its `settings` follow `setCalibrationSettings`. */
  view: CalibrationView;
  /** The next this many calibration views answer 503 `calibration-pending`. */
  calibrationPending: number;
  readonly calibrationCalls: number[];
  readonly settingsWrites: CalibrationSettings[];
  /** The page size of `list` (the server's is `OUTCOME_LIMITS.listPage`). */
  pageSize: number;
}

/** A server that has learned nothing yet: learning on, no outcomes. */
export const EMPTY_CALIBRATION: CalibrationView = {
  settings: { enabled: true, learnFrom: null },
  inUse: false,
  refused: false,
  updating: false,
  fittedAt: 0,
  outcomes: 0,
  outcomesUsed: 0,
  effectiveOutcomes: 0,
  leftOut: [],
  overall: { profileId: null, factor: 1, outcomes: 0, effectiveOutcomes: 0 },
  profiles: (['relaxed', 'brisk', 'running', 'sprint'] as const).map((profileId) => ({
    profileId,
    factor: 1,
    outcomes: 0,
    effectiveOutcomes: 0,
  })),
  stations: [],
};

const notFound = (): ApiFailure =>
  new ApiFailure(
    'not-found',
    'This outcome is no longer on your Sprinter server.',
    404,
    'not-found',
  );

export function memoryOutcomes(
  initial: readonly StoredOutcome[] = [],
  view: CalibrationView = EMPTY_CALIBRATION,
): MemoryOutcomes {
  const items = new Map(initial.map((o) => [o.record.id, o] as const));
  const check = (): void => {
    if (log.failure !== null) {
      throw log.failure;
    }
  };
  const log: MemoryOutcomes = {
    items,
    imports: [],
    failure: null,
    view,
    settingsWrites: [],
    calibrationPending: 0,
    calibrationCalls: [],
    pageSize: OUTCOME_LIMITS.listPage,
    async calibration() {
      check();
      log.calibrationCalls.push(Date.now());
      if (log.calibrationPending > 0) {
        log.calibrationPending -= 1;
        throw new ApiFailure(
          'calibration-pending',
          'Your Sprinter server is still working out what it learned from your outcomes.',
          503,
          'calibration-pending',
          1,
        );
      }
      return log.view;
    },
    async setCalibrationSettings(settings) {
      check();
      log.settingsWrites.push(settings);
      log.view = { ...log.view, settings, updating: true };
      return settings;
    },
    async list(offset) {
      check();
      const all = [...items.values()].sort((a, b) => b.record.at - a.record.at);
      const page = all.slice(offset, offset + log.pageSize);
      return { items: page, more: page.length === log.pageSize };
    },
    async add(outcome) {
      check();
      items.set(outcome.record.id, outcome);
      return outcome;
    },
    async setSpare(id, spareS) {
      check();
      const found = items.get(id);
      if (found === undefined) {
        throw notFound();
      }
      const updated = { ...found, record: { ...found.record, spare_s: spareS } };
      items.set(id, updated);
      return updated;
    },
    async remove(id) {
      check();
      if (!items.delete(id)) {
        throw notFound();
      }
    },
    async exportAll(): Promise<OutcomeExport> {
      check();
      return {
        format_version: 1,
        exported_at: 0,
        app_version: 'sprinter-server test',
        records: [...items.values()].map((o) => o.record),
      };
    },
    async importFile(json) {
      check();
      log.imports.push(json);
      const file = JSON.parse(json) as OutcomeExport;
      let added = 0;
      for (const record of file.records) {
        if (!items.has(record.id)) {
          items.set(record.id, { record, display: null });
          added += 1;
        }
      }
      return { added, skipped: file.records.length - added };
    },
  };
  return log;
}

/**
 * A server that has learned from twelve outcomes: faster than the model at Rotterdam Centraal 6
 * → 14 (with a learned correction), slower at Utrecht Centraal 5 → 18 (no seconds on one pair).
 */
export const LEARNED_CALIBRATION: CalibrationView = {
  ...EMPTY_CALIBRATION,
  inUse: true,
  fittedAt: 1_797_231_000,
  outcomes: 13,
  outcomesUsed: 12,
  effectiveOutcomes: 11.6,
  leftOut: [{ reason: 'platform-unknown', outcomes: 1 }],
  overall: { profileId: null, factor: 0.96, outcomes: 12, effectiveOutcomes: 11.6 },
  profiles: [
    { profileId: 'relaxed', factor: 0.96, outcomes: 0, effectiveOutcomes: 0 },
    { profileId: 'brisk', factor: 0.96, outcomes: 0, effectiveOutcomes: 0 },
    { profileId: 'running', factor: 0.92, outcomes: 12, effectiveOutcomes: 11.6 },
    { profileId: 'sprint', factor: 0.96, outcomes: 0, effectiveOutcomes: 0 },
  ],
  stations: [
    {
      complexId: 'stoparea:17894',
      name: 'Rotterdam Centraal',
      outcomes: 9,
      room: 6,
      just: 2,
      missed: 1,
      timed: 5,
      medianVsModelS: -8.4,
      pairs: [
        {
          fromPlatform: { id: '2993768', code: '6', mode: 'rail' },
          toPlatform: { id: '2993758', code: '14', mode: 'rail' },
          outcomes: 9,
          room: 6,
          just: 2,
          missed: 1,
          timed: 5,
          medianVsModelS: -8.4,
          lastAt: 1_797_230_000,
          corrections: [
            { bucket: 'weekday-peak', correctionS: -6.2, outcomes: 7, effectiveOutcomes: 6.8 },
          ],
        },
      ],
    },
    {
      complexId: 'stoparea:17843',
      name: 'Utrecht Centraal',
      outcomes: 4,
      room: 1,
      just: 1,
      missed: 2,
      timed: 2,
      medianVsModelS: 12,
      pairs: [
        {
          fromPlatform: { id: 'ut-5', code: '5', mode: 'rail' },
          toPlatform: { id: 'ut-18', code: '18', mode: 'rail' },
          outcomes: 3,
          room: 1,
          just: 0,
          missed: 2,
          timed: 2,
          medianVsModelS: 12,
          lastAt: 1_797_229_000,
          corrections: [],
        },
        {
          fromPlatform: { id: 'ut-x', code: null, mode: null },
          toPlatform: { id: 'ut-18', code: '18', mode: 'rail' },
          outcomes: 1,
          room: 0,
          just: 1,
          missed: 0,
          timed: 0,
          medianVsModelS: null,
          lastAt: 1_797_228_000,
          corrections: [],
        },
      ],
    },
  ],
};

// ---- accounts ---------------------------------------------------------------------------------

/** The recovery code and recovery link token the stand-in accepts. */
export const GOOD_CODE = 'abcd-efgh-ijkl';
export const GOOD_LINK = 'L'.repeat(43);
export const RECOVERY_CODES = Array.from({ length: 8 }, (_, i) => `code-${i}-${i}${i}${i}${i}`);

const signedOut = (): ApiFailure => new ApiFailure('signed-out', signedOutText, 401, 'signed-out');
const stepUpNeeded = (): ApiFailure =>
  new ApiFailure('step-up-required', 'Confirm with your passkey first.', 403, 'step-up-required');
const refused = (code: NonNullable<ApiFailure['code']>, text: string, status = 403): ApiFailure =>
  new ApiFailure('refused', text, status, code);

/** A random-looking id with the server's id pattern. */
function fakeId(prefix: string, n: number): string {
  return `${prefix}${String(n).padStart(4, '0')}abcdefghijklmnop`;
}

/** A favourite as the server lists it: available while both stations are in the timetable. */
function favouriteView(f: Favourite): FavouriteView {
  const known = (id: string): boolean => STATIONS.some((s) => s.id === id);
  return {
    fromId: f.fromId,
    toId: f.toId,
    label: f.label ?? null,
    available: known(f.fromId) && known(f.toId),
  };
}

/** Why the server would refuse this list of favourites (its rules); null when it accepts it. */
export function favouritesRefusal(list: readonly Favourite[]): string | null {
  if (list.length > FAVOURITE_LIMITS.maxItems) {
    return 'too many favourites';
  }
  const pairs = new Set<string>();
  for (const f of list) {
    const pair = `${f.fromId}>${f.toId}`;
    if (f.fromId === f.toId || pairs.has(pair)) {
      return 'each from-to pair once, from and to different';
    }
    pairs.add(pair);
    const label = f.label ?? null;
    if (
      label !== null &&
      (label.length === 0 ||
        label.length > FAVOURITE_LIMITS.labelMaxLength ||
        label.trim() !== label ||
        /[\p{Cc}\p{Cf}]/u.test(label))
    ) {
      return 'invalid label';
    }
  }
  return null;
}

/** A server whose operator has set none of the privacy notice's texts. */
export const NO_OPERATOR: OperatorTexts = {
  name: null,
  contact: null,
  backupRetention: null,
  proxyLogs: null,
};

export interface AccountsOptions {
  /** Signed in at start (default true). */
  readonly signedIn?: boolean;
  readonly role?: AdminAccount['role'];
  readonly username?: string;
  /** No admin yet and a device token configured. */
  readonly claimable?: boolean;
  readonly signUp?: AuthState['signUp'];
  /** The account's stored profiles (default: the engine's defaults). */
  readonly profiles?: Partial<ProfileSet>;
  readonly active?: MobilityProfile['id'];
  /** The account's favourites (default none). */
  readonly favourites?: readonly Favourite[];
  /** Whether the first-run walkthrough was seen (default true). */
  readonly onboarded?: boolean;
  /** The operator's privacy-notice texts the server sends (default: none set). */
  readonly operator?: OperatorTexts;
  /** The modes the account leaves out of its searches (default none). */
  readonly excludedModes?: readonly Mode[];
}

/** Accounts in memory with the server's rules, as `AccountApi` and `AdminApi`. */
export interface AccountsFake {
  readonly account: AccountApi;
  readonly admin: AdminApi;
  auth: AuthState;
  /** A passkey check happened in this session (sign-in, sign-up, claim or step-up). */
  steppedUp: boolean;
  stepUps: number;
  readonly calls: string[];
  passkeys: PasskeyView[];
  sessions: SessionView[];
  profiles: ProfilesView;
  readonly profileWrites: (readonly MobilityProfile[])[];
  favourites: FavouriteView[];
  readonly favouriteWrites: (readonly Favourite[])[];
  settings: AccountSettings;
  readonly settingsWrites: AccountSettingsUpdate[];
  accounts: AdminAccount[];
  links: LinkView[];
  signUpSettings: SignUpSettings;
  /** When the daily and the account cap last refused a sign-up. */
  capsHit: { perDay: number | null; maxAccounts: number | null };
  readonly bulks: BulkAction[];
  audit: AuditEntry[];
  /** The account's security events, newest first (`GET /api/account/events`). */
  events: AccountEvent[];
  readonly claims: { token: string; username: string; phone: ClaimProfiles }[];
  readonly signUps: { username: string; invite: string | null }[];
  /** Set to make the next calls fail (any method but `state`). */
  failure: ApiFailure | null;
  /** The session ends on the server: the next call answers signed-out. */
  endSession(): void;
}

export function memoryAccounts(options: AccountsOptions = {}): AccountsFake {
  const now = SAMPLE_NOW;
  let counter = 0;
  const username = options.username ?? 'rider';
  const view = (role: AdminAccount['role'], name = username) => ({
    id: fakeId('acct', 1),
    username: name,
    role,
    createdAt: now - 30 * 86400,
    lastSeenAt: now - (now % 86400),
  });
  const me = view(options.role ?? 'user');
  const base: AuthState = {
    account: options.signedIn === false ? null : me,
    recoveryOnly: false,
    stepUpUntil: null,
    signUp: options.signUp ?? (options.claimable === true ? 'unavailable' : 'open'),
    claimable: options.claimable === true,
    inactiveDays: 548,
    sessionIdleDays: 30,
    sessionMaxDays: 180,
    auditDays: 365,
    operator: options.operator ?? NO_OPERATOR,
  };
  const profileSet = { ...DEFAULT_PROFILES, ...options.profiles };
  const fake: AccountsFake = {
    account: undefined as unknown as AccountApi,
    admin: undefined as unknown as AdminApi,
    auth: base,
    steppedUp: options.signedIn !== false,
    stepUps: 0,
    calls: [],
    passkeys: [
      {
        id: fakeId('pkey', 1),
        label: 'Phone',
        createdAt: now - 30 * 86400,
        lastUsedAt: now - 3600,
        synced: true,
      },
    ],
    sessions: [
      {
        id: fakeId('sess', 1),
        createdAt: now - 86400,
        lastUsedAt: now - 60,
        expiresAt: now + 179 * 86400,
        current: true,
        recoveryOnly: false,
      },
      {
        id: fakeId('sess', 2),
        createdAt: now - 10 * 86400,
        lastUsedAt: now - 5 * 86400,
        expiresAt: now + 170 * 86400,
        current: false,
        recoveryOnly: false,
      },
    ],
    profiles: {
      profiles: PROFILE_ORDER.map((id) => profileSet[id]),
      active: options.active ?? 'running',
    },
    profileWrites: [],
    favourites: (options.favourites ?? []).map(favouriteView),
    favouriteWrites: [],
    settings: {
      onboarded: options.onboarded ?? true,
      excludedModes: [...(options.excludedModes ?? [])],
    },
    settingsWrites: [],
    accounts: [
      {
        ...me,
        disabled: false,
        outcomes: 12,
        passkeys: 1,
        sessions: 2,
      },
      {
        ...view('user', 'second'),
        id: fakeId('acct', 2),
        disabled: false,
        outcomes: 3,
        passkeys: 1,
        sessions: 1,
      },
    ],
    links: [],
    signUpSettings: { mode: 'open', perAddressPerHour: 3, perDay: 20, maxAccounts: 200 },
    capsHit: { perDay: null, maxAccounts: null },
    bulks: [],
    audit: [
      {
        id: 2,
        at: now - 60,
        actorId: fakeId('acct', 1),
        actor: username,
        action: 'account.disabled',
        targetId: fakeId('acct', 2),
        target: 'second',
      },
      {
        id: 1,
        at: now - 120,
        actorId: null,
        actor: null,
        action: 'account.deleted-inactive',
        targetId: 'gone0000abcdefghijklmnop',
        target: null,
      },
    ],
    events: [
      { id: 3, at: now - 60, action: 'recovery.link-used', actor: 'admin' },
      { id: 2, at: now - 120, action: 'link.recovery-created', actor: 'admin' },
      { id: 1, at: now - 86400, action: 'passkey.added', actor: 'you' },
    ],
    claims: [],
    signUps: [],
    failure: null,
    endSession() {
      fake.auth = { ...fake.auth, account: null, recoveryOnly: false };
      fake.steppedUp = false;
    },
  };

  const state = (): AuthState => ({
    ...fake.auth,
    stepUpUntil: fake.auth.account !== null && fake.steppedUp ? now + 300 : null,
  });
  const enter = (name: string, extra?: () => void): void => {
    fake.calls.push(name);
    if (fake.failure !== null) {
      throw fake.failure;
    }
    extra?.();
  };
  /** A full session (not recovery-only). */
  const full = (name: string): void =>
    enter(name, () => {
      if (fake.auth.account === null) {
        throw signedOut();
      }
      if (fake.auth.recoveryOnly) {
        throw refused('recovery-only', 'This recovery session can only add a new passkey.');
      }
    });
  const sensitive = (name: string): void => {
    full(name);
    if (!fake.steppedUp) {
      throw stepUpNeeded();
    }
  };
  const admin = (name: string): void => {
    full(name);
    if (fake.auth.account?.role !== 'admin') {
      throw refused('forbidden', 'Only an admin can do this.');
    }
    if (!fake.steppedUp) {
      throw stepUpNeeded();
    }
  };
  const signIn = (account: NonNullable<AuthState['account']>, recoveryOnly = false): void => {
    fake.auth = { ...fake.auth, account, recoveryOnly };
    fake.steppedUp = !recoveryOnly;
  };
  const created = (role: AdminAccount['role'], name: string) => ({
    ...view(role, name),
    id: fakeId('acct', 50 + ++counter),
    createdAt: now,
    lastSeenAt: now - (now % 86400),
  });
  const findAccount = (id: string): AdminAccount => {
    const found = fake.accounts.find((a) => a.id === id);
    if (found === undefined) {
      throw new ApiFailure(
        'not-found',
        'This is no longer on your Sprinter server.',
        404,
        'not-found',
      );
    }
    return found;
  };
  const replaceAccount = (next: AdminAccount): AdminAccount => {
    fake.accounts = fake.accounts.map((a) => (a.id === next.id ? next : a));
    return next;
  };
  const link = (
    kind: LinkCreated['kind'],
    accountId: string | null,
    hours: number,
  ): LinkCreated => {
    const id = fakeId('link', ++counter);
    const token = `${kind === 'invite' ? 'I' : 'R'}${String(counter).padStart(42, '0')}`;
    const target = accountId === null ? null : findAccount(accountId);
    fake.links = [
      {
        id,
        kind,
        accountId,
        username: target?.username ?? null,
        createdAt: now,
        expiresAt: now + hours * 3600,
        usedAt: null,
      },
      ...fake.links,
    ];
    return { id, kind, token, expiresAt: now + hours * 3600 };
  };

  const account: AccountApi = {
    async state() {
      fake.calls.push('state');
      return state();
    },
    async signUp(acct, invite) {
      enter('signUp');
      if (fake.auth.signUp === 'closed') {
        throw refused('sign-up-closed', 'Sign-up is closed on this Sprinter server.');
      }
      if (fake.auth.signUp === 'invite' && invite === null) {
        throw refused('invite-invalid', 'Sign-up needs a valid invite link from the admin.');
      }
      if (fake.accounts.some((a) => a.username === acct.username.toLowerCase())) {
        throw new ApiFailure(
          'conflict',
          'This username is taken. Choose another.',
          409,
          'username-taken',
        );
      }
      fake.signUps.push({ username: acct.username, invite });
      signIn(created('user', acct.username.toLowerCase()));
      return { state: state(), recoveryCodes: RECOVERY_CODES };
    },
    async signIn() {
      enter('signIn');
      signIn(me);
      return state();
    },
    async recover(name, code) {
      enter('recover');
      if (name.toLowerCase() !== username || code !== GOOD_CODE) {
        throw refused('recovery-failed', 'Recovery refused.', 401);
      }
      signIn(me, true);
      return state();
    },
    async recoverWithLink(token) {
      enter('recoverWithLink');
      if (token !== GOOD_LINK) {
        throw refused('recovery-failed', 'Recovery refused.', 401);
      }
      signIn(me, true);
      return state();
    },
    async claim(token, acct, phone) {
      enter('claim');
      if (!fake.auth.claimable) {
        throw new ApiFailure(
          'conflict',
          'This Sprinter server already has its admin account.',
          409,
          'claim-unavailable',
        );
      }
      if (token !== TOKEN) {
        throw new ApiFailure('refused', 'Your Sprinter server refused this device token.', 401);
      }
      fake.claims.push({ token, username: acct.username, phone });
      fake.auth = { ...fake.auth, claimable: false, signUp: 'open' };
      signIn(created('admin', acct.username.toLowerCase()));
      return { state: state(), recoveryCodes: RECOVERY_CODES };
    },
    async stepUp() {
      full('stepUp');
      fake.steppedUp = true;
      fake.stepUps += 1;
      return state();
    },
    async signOut() {
      enter('signOut');
      if (fake.auth.account === null) {
        throw signedOut();
      }
      fake.endSession();
    },
    async passkeys() {
      full('passkeys');
      return fake.passkeys;
    },
    async addPasskey(label) {
      enter('addPasskey');
      if (fake.auth.account === null) {
        throw signedOut();
      }
      if (!fake.auth.recoveryOnly && !fake.steppedUp) {
        throw stepUpNeeded();
      }
      const added: PasskeyView = {
        id: fakeId('pkey', 10 + ++counter),
        label: label ?? 'Passkey',
        createdAt: now,
        lastUsedAt: null,
        synced: false,
      };
      fake.passkeys = [...fake.passkeys, added];
      if (fake.auth.recoveryOnly) {
        signIn(fake.auth.account); // the server's new full session
      }
      return added;
    },
    async renamePasskey(id, label) {
      full('renamePasskey');
      const found = fake.passkeys.find((p) => p.id === id);
      if (found === undefined) {
        throw new ApiFailure('not-found', 'Gone.', 404, 'not-found');
      }
      const renamed = { ...found, label };
      fake.passkeys = fake.passkeys.map((p) => (p.id === id ? renamed : p));
      return renamed;
    },
    async removePasskey(id) {
      sensitive('removePasskey');
      if (fake.passkeys.length === 1) {
        throw new ApiFailure('conflict', 'Last passkey.', 409, 'last-passkey');
      }
      fake.passkeys = fake.passkeys.filter((p) => p.id !== id);
    },
    async sessions() {
      full('sessions');
      return fake.sessions;
    },
    async endSession(id) {
      full('endSession');
      fake.sessions = fake.sessions.filter((s) => s.id !== id);
    },
    async signOutOthers() {
      full('signOutOthers');
      fake.sessions = fake.sessions.filter((s) => s.current);
    },
    async newRecoveryCodes() {
      sensitive('newRecoveryCodes');
      return RECOVERY_CODES.map((c) => `new-${c}`);
    },
    async exportAll() {
      full('exportAll');
      const acct = fake.auth.account;
      if (acct === null) {
        throw signedOut();
      }
      return {
        formatVersion: 1,
        exportedAt: now,
        account: acct,
        privacyAcceptedAt: acct.createdAt,
        disabled: false,
        passkeys: fake.passkeys,
        sessions: fake.sessions,
        recoveryCodesLeft: 8,
        profiles: fake.profiles,
        favourites: fake.favourites.map(({ fromId, toId, label }) => ({ fromId, toId, label })),
        settings: fake.settings,
        calibrationSettings: { enabled: true, learnFrom: null },
        outcomes: [],
        audit: [],
      };
    },
    async events(before) {
      full('events');
      const older = fake.events.filter((e) => before === null || e.id < before);
      return {
        entries: older.slice(0, 2),
        nextBefore: older.length > 2 ? (older[1]?.id ?? null) : null,
      };
    },
    async deleteAccount(confirm) {
      sensitive('deleteAccount');
      if (confirm.toLowerCase() !== fake.auth.account?.username) {
        throw new ApiFailure(
          'invalid',
          'Type your username exactly as it is to confirm.',
          422,
          'confirmation-mismatch',
        );
      }
      fake.endSession();
    },
    async profiles() {
      full('profiles');
      return fake.profiles;
    },
    async saveProfiles(list) {
      full('saveProfiles');
      fake.profileWrites.push(list);
      fake.profiles = { ...fake.profiles, profiles: [...list] };
      return fake.profiles;
    },
    async setActiveProfile(id) {
      full('setActiveProfile');
      fake.profiles = { ...fake.profiles, active: id };
      return fake.profiles;
    },
    async favourites() {
      full('favourites');
      return { favourites: fake.favourites };
    },
    async saveFavourites(list) {
      full('saveFavourites');
      const refused = favouritesRefusal(list);
      if (refused !== null) {
        throw new ApiFailure('invalid', refused, 422, null);
      }
      fake.favouriteWrites.push(list);
      fake.favourites = list.map(favouriteView);
      return { favourites: fake.favourites };
    },
    async settings() {
      full('settings');
      return fake.settings;
    },
    async saveSettings(update) {
      full('saveSettings');
      fake.settingsWrites.push(update);
      // As the server: only the settings the update names change.
      fake.settings = {
        onboarded: update.onboarded ?? fake.settings.onboarded,
        excludedModes: update.excludedModes ?? fake.settings.excludedModes ?? [],
      };
      return fake.settings;
    },
  };

  const adminApi: AdminApi = {
    async accounts() {
      admin('admin.accounts');
      return fake.accounts;
    },
    async setDisabled(id, disabled) {
      admin('admin.setDisabled');
      return replaceAccount({ ...findAccount(id), disabled, sessions: disabled ? 0 : 1 });
    },
    async setRole(id, role) {
      admin('admin.setRole');
      const target = findAccount(id);
      if (
        role === 'user' &&
        fake.accounts.filter((a) => a.role === 'admin').length === 1 &&
        target.role === 'admin'
      ) {
        throw new ApiFailure('conflict', 'Last admin.', 409, 'last-admin');
      }
      return replaceAccount({ ...target, role });
    },
    async deleteAccount(id) {
      admin('admin.deleteAccount');
      findAccount(id);
      fake.accounts = fake.accounts.filter((a) => a.id !== id);
    },
    async recoveryLink(id) {
      admin('admin.recoveryLink');
      return link('recovery', id, 24);
    },
    async invite(hours) {
      admin('admin.invite');
      return link('invite', null, hours);
    },
    async links() {
      admin('admin.links');
      return fake.links;
    },
    async revokeLink(id) {
      admin('admin.revokeLink');
      fake.links = fake.links.filter((l) => l.id !== id);
    },
    async signUpSettings() {
      admin('admin.signUpSettings');
      return signUpView();
    },
    async setSignUpSettings(settings) {
      admin('admin.setSignUpSettings');
      fake.signUpSettings = settings;
      return signUpView();
    },
    async bulk(action) {
      admin('admin.bulk');
      fake.bulks.push(action);
      const hit = fake.accounts.filter(
        (a) =>
          a.role === 'user' &&
          a.outcomes === 0 &&
          a.createdAt >= action.createdFrom &&
          a.createdAt < action.createdTo,
      );
      const ids = new Set(hit.map((a) => a.id));
      fake.accounts =
        action.action === 'delete'
          ? fake.accounts.filter((a) => !ids.has(a.id))
          : fake.accounts.map((a) => (ids.has(a.id) ? { ...a, disabled: true, sessions: 0 } : a));
      return { accounts: hit.length };
    },
    async audit(before) {
      admin('admin.audit');
      const older = fake.audit.filter((e) => before === null || e.id < before);
      return {
        entries: older.slice(0, 1),
        nextBefore: older.length > 1 ? (older[0]?.id ?? null) : null,
      };
    },
  };
  function signUpView(): SignUpView {
    return {
      ...fake.signUpSettings,
      accounts: fake.accounts.length,
      createdLastDay: fake.accounts.filter((a) => a.createdAt > now - 86400).length,
      perDayHitAt: fake.capsHit.perDay,
      maxAccountsHitAt: fake.capsHit.maxAccounts,
    };
  }
  return Object.assign(fake, { account, admin: adminApi });
}
