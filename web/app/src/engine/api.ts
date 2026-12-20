/**
 * The interfaces between the screens and the Sprinter server.
 *
 * The app plans nothing itself: every search, re-estimate and outcome goes to the server's API
 * (`remote-engine.ts`, `remote-outcomes.ts`), and so does everything about accounts
 * (`remote-account.ts`). The shapes are the generated contracts from
 * `@sprinter/contracts`, so they match what the server sends. Results refer to stations,
 * platforms and trips by row index into the server's timetable snapshot; `SearchView.lookup`
 * names every index a result uses (its keys are those indices as strings).
 *
 * Tests give the screens their own implementations of these interfaces (`src/test/`).
 */
import type {
  AccountEventsPage,
  AccountExport,
  AdminAccount,
  AuditPage,
  AuthState,
  BulkAction,
  AccountSettings,
  AccountSettingsUpdate,
  BulkResult,
  CalibrationSettings,
  Favourite,
  FavouritesView,
  CalibrationView,
  CoachRequest,
  CoachView,
  ImportResult,
  Itinerary,
  LinkCreated,
  LinkView,
  MobilityProfile,
  OutcomeExport,
  PasskeyView,
  ProfileId,
  ProfilesView,
  RealtimeLive,
  RealtimePlanned,
  ReestimateRequest,
  Risk,
  SearchRequest,
  SearchView,
  SessionView,
  SignUpResult,
  SignUpSettings,
  SignUpView,
  StationOption,
  StatusView,
  StoredOutcome,
  TransferEstimate,
} from '@sprinter/contracts';

/** UTC seconds since 1970-01-01 (CLAUDE.md rule 1). */
export type Epoch = number;
export type Seconds = number;

/** Whether a search used the server's realtime overlay, and why not. */
export type RealtimeStatus = RealtimeLive | RealtimePlanned;
export type PlannedReason = RealtimePlanned['reason'];
export type SlackBand = Itinerary['worstSlackBand'];
export type RiskBand = Risk['band'];

/** Planning on the server. */
export interface AppEngine {
  /** `GET /api/status`: the data the server plans with, its ages and whether it can search. */
  status(): Promise<StatusView>;
  /** `GET /api/station-options`: every station of the server's timetable, sorted by name. */
  stations(): Promise<readonly StationOption[]>;
  /** `POST /api/search`. The server applies its realtime overlay when it has a usable one. */
  search(request: SearchRequest): Promise<SearchView>;
  /**
   * `POST /api/reestimate`: your estimate for a transfer after a live platform change. `null` =
   * no legal path to that platform, or the platform is unknown (never a guess). Carries the
   * search's `snapshotId`; fails with `snapshot-changed` when the server's timetable changed.
   */
  reestimate(request: ReestimateRequest): Promise<TransferEstimate | null>;
  /**
   * `POST /api/coach`: which coach to ride in at each change of one itinerary of a search, and
   * the itinerary estimated again from the trains' positions (decision D30). Fails with 503
   * `not-configured` when the server has no NS key, and with 429 when its NS budget is spent.
   */
  coach(request: CoachRequest): Promise<CoachView>;
}

/** One page of the outcome log, newest first. */
export interface OutcomePage {
  readonly items: StoredOutcome[];
  /** True when the page is full, so older outcomes may follow (`list` from `offset + items`). */
  readonly more: boolean;
}

/** Your outcome log, stored on the server (decisions D16, D19). */
export interface OutcomeLog {
  /** One page, newest first, from `offset`; at most `OUTCOME_LIMITS.listPage` outcomes. */
  list(offset: number): Promise<OutcomePage>;
  /** Stores the outcome under its record's id. */
  add(outcome: StoredOutcome): Promise<StoredOutcome>;
  /** Sets the seconds to spare (null clears them). Fails with `not-found` for an unknown id. */
  setSpare(id: string, spareS: number | null): Promise<StoredOutcome>;
  /** Fails with `not-found` for an unknown id. */
  remove(id: string): Promise<void>;
  /** The whole log as an export file. */
  exportAll(): Promise<OutcomeExport>;
  /** Sends an export file (JSON text) as it is; the server adds the records whose id is new. */
  importFile(json: string): Promise<ImportResult>;
  /**
   * `GET /api/calibration`: what the server learned from these outcomes (speed factors, per
   * station and platform pair your history and the learned corrections).
   */
  calibration(): Promise<CalibrationView>;
  /**
   * `PUT /api/calibration/settings`: learning on or off, and from when outcomes count. The
   * server learns again in the background; nothing is deleted.
   */
  setCalibrationSettings(settings: CalibrationSettings): Promise<CalibrationSettings>;
}

/** What a new account or the claim sends besides the passkey. */
export interface NewAccount {
  readonly username: string;
  /** A name for the passkey ("iPhone"); null: the server's default. */
  readonly label: string | null;
}

/** The phone's edited profiles, sent with the claim of the first admin account. */
export interface ClaimProfiles {
  readonly profiles: readonly MobilityProfile[];
  readonly activeProfile: ProfileId | null;
}

/**
 * Sign-up, sign-in, recovery, the claim, step-up, the signed-in account, its profiles,
 * favourites and settings (`/api/auth`, `/api/account`, `/api/profiles`, `/api/favourites`). The passkey ceremonies (options from the
 * server, the browser's passkey dialog, the answer to the server) are one call each.
 */
export interface AccountApi {
  /** `GET /api/auth/state`: signed in or not, the sign-up mode, retention. */
  state(): Promise<AuthState>;
  /** A new account with a new passkey; the answer holds its 8 recovery codes, shown once. */
  signUp(account: NewAccount, invite: string | null): Promise<SignUpResult>;
  /** Sign in with a passkey this device holds for the site (no username). */
  signIn(): Promise<AuthState>;
  /** A recovery-only session from a username and recovery code. */
  recover(username: string, code: string): Promise<AuthState>;
  /** A recovery-only session from an admin's recovery link token. */
  recoverWithLink(token: string): Promise<AuthState>;
  /** The first admin account, with the device token, while no admin exists. */
  claim(deviceToken: string, account: NewAccount, phone: ClaimProfiles): Promise<SignUpResult>;
  /** A fresh passkey check in this session (step-up). */
  stepUp(): Promise<AuthState>;
  signOut(): Promise<void>;
  passkeys(): Promise<PasskeyView[]>;
  /** A new passkey for this account. In a recovery session this ends recovery: the server
   * answers with a new full session. */
  addPasskey(label: string | null): Promise<PasskeyView>;
  renamePasskey(id: string, label: string): Promise<PasskeyView>;
  removePasskey(id: string): Promise<void>;
  sessions(): Promise<SessionView[]>;
  endSession(id: string): Promise<void>;
  signOutOthers(): Promise<void>;
  /** 8 new recovery codes; the older ones stop working. */
  newRecoveryCodes(): Promise<string[]>;
  /** Everything the server holds about the account. */
  exportAll(): Promise<AccountExport>;
  /** Recent security events, newest first; `before` (an event id) for older ones. Who acted is
   * "you", "admin" or "system", never another account. */
  events(before: number | null): Promise<AccountEventsPage>;
  /** Deletes the account and all its data; the username typed again confirms it. */
  deleteAccount(confirmUsername: string): Promise<void>;
  /** The account's four profiles and the one new searches start with. */
  profiles(): Promise<ProfilesView>;
  /** Stores all four profiles. */
  saveProfiles(profiles: readonly MobilityProfile[]): Promise<ProfilesView>;
  setActiveProfile(id: ProfileId): Promise<ProfilesView>;
  /** The account's favourite journeys, in their order (`GET /api/favourites`). */
  favourites(): Promise<FavouritesView>;
  /** Replaces the whole ordered list (`PUT /api/favourites`). */
  saveFavourites(favourites: readonly Favourite[]): Promise<FavouritesView>;
  /** The account's app settings: whether the first-run walkthrough was seen, and the modes it
   * leaves out of searches (decision D34). */
  settings(): Promise<AccountSettings>;
  /** Changes the settings the update names; answers them all. */
  saveSettings(settings: AccountSettingsUpdate): Promise<AccountSettings>;
}

/** The admin routes (`/api/admin`): account metadata, links, sign-up, audit. */
export interface AdminApi {
  /** Newest account first. */
  accounts(): Promise<AdminAccount[]>;
  setDisabled(accountId: string, disabled: boolean): Promise<AdminAccount>;
  setRole(accountId: string, role: AdminAccount['role']): Promise<AdminAccount>;
  deleteAccount(accountId: string): Promise<void>;
  /** A single-use recovery link for the account, valid 24 hours; its token is shown once. */
  recoveryLink(accountId: string): Promise<LinkCreated>;
  /** A single-use invite link; its token is shown once. */
  invite(validHours: number): Promise<LinkCreated>;
  /** Links not yet expired, newest first. */
  links(): Promise<LinkView[]>;
  revokeLink(linkId: string): Promise<void>;
  /** The sign-up settings, the number of accounts, and when a cap last refused a sign-up. */
  signUpSettings(): Promise<SignUpView>;
  setSignUpSettings(settings: SignUpSettings): Promise<SignUpView>;
  /** Disable or delete the user accounts without outcomes created in a time range. */
  bulk(action: BulkAction): Promise<BulkResult>;
  /** Newest first; `before` (an entry id) for older entries. */
  audit(before: number | null): Promise<AuditPage>;
}
