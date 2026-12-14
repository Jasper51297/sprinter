/**
 * English texts used across the app: the shell (header, navigation, footer), times and
 * durations, and the message for every failure of a server request (`engine/http.ts`).
 */
export const common = {
  // Times and durations (domain/time.ts). Numbers are formatted for the language.
  'time.seconds': '{n} s',
  'time.minutes': '{n} min',
  'time.hoursMinutes': '{h} h {mm} min',
  'time.signedSeconds': '{sign}{n} s',
  'time.signedMinutes': '{sign}{n} min',
  'time.justNow': 'just now',
  'time.minutesOld': '{n} min old',
  'time.hoursOld': '{n} h old',
  'time.daysOld': { one: '{count} day old', other: '{count} days old' },
  'time.secondsOld': '{n} s old',
  'time.today': 'Today',
  'time.tomorrow': 'Tomorrow',

  // The shell (App.tsx, main.tsx, components).
  'app.name': 'Sprinter',
  'app.starting': 'Starting Sprinter…',
  'app.signedInAs': 'Signed in as {username}',
  'app.signedInAsAdmin': 'Signed in as {username} (admin)',
  'app.noStorage':
    'Sprinter cannot store data in this browser (private mode?). It needs local storage for your ' +
    'latest search.',
  'app.storageFailed': 'Sprinter could not open its storage on this phone.',
  'app.crashed': 'Something went wrong in the app. Reload to try again.',
  'app.reload': 'Reload',
  'app.updateReady': 'A new version of Sprinter is ready.',
  'app.updateReload': 'Reload to update',
  'app.skipToContent': 'Skip to content',
  'nav.label': 'Main',
  'nav.search': 'Search',
  'nav.results': 'Results',
  'nav.history': 'History',
  'nav.profiles': 'Profiles',
  'nav.settings': 'Settings',
  'footer.data':
    'Timetables: GTFS-NL by OVapi from NDOV Loket data (CC0). Delay history: {rdt} (CC BY 4.0). ' +
    'Station maps: © {osm} (ODbL).',
  'footer.osm': 'OpenStreetMap contributors',
  'footer.estimates': "Sprinter's transfer estimates are its own, not NS information.",
  'header.dataset': '{name}: {age}',
  'header.datasetNone': '{name}: none',
  'header.datasetAgeUnknown': '{name}: age unknown',
  'header.timetable': 'Timetable',
  'header.delays': 'Delays',
  'header.maps': 'Station maps: {state}',
  'header.mapsLoaded': 'loaded',
  'header.mapsNone': 'none',
  'header.connecting': 'Connecting to your Sprinter server…',
  'header.notConnected': 'Not connected yet.',
  'header.liveUnknown': 'Live: unknown',
  'common.tryAgain': 'Try again',
  'common.trying': 'Trying…',
  'common.cancel': 'Cancel',
  'common.close': 'Close',

  // Failures of server requests (engine/http.ts), one message per kind and error code.
  'error.app': 'Something went wrong in the app. Try again.',
  'error.offline': 'Offline: Sprinter needs a connection to your server.',
  'error.noConnection': 'No connection to your Sprinter server.',
  'error.timeout': 'No connection to your Sprinter server. It did not answer within {s} s.',
  'error.proxy': 'No connection to your Sprinter server. The proxy in front of it got no answer.',
  'error.signedOut': 'You are signed out. Sign in again.',
  'error.accountChanged':
    'Another tab or window changed the account this browser is signed in with. Sprinter ' +
    'switches to it.',
  'error.retryLater': 'later',
  'error.retrySeconds': 'in {n} s',
  'error.retryMinutes': 'in {n} min',
  'error.noData':
    'Your Sprinter server has no timetable yet. Its worker builds one when it first starts; ' +
    'try again in a few minutes.',
  'error.warmingUp':
    'Your Sprinter server is starting its routing engine. Try again in a few seconds.',
  'error.busy': 'Your Sprinter server is busy. Try again in a moment.',
  'error.calibrationPending':
    'Your Sprinter server is still working out what it learned from your outcomes.',
  'error.stepUpRequired': 'Confirm with your passkey first.',
  'error.recoveryOnly': 'This recovery session can only add a new passkey.',
  'error.adminOnly': 'Only an admin can do this.',
  'error.passkeyRejected': 'This passkey was not accepted.',
  'error.challengeExpired': 'The passkey request expired. Tap the button to start again.',
  'error.claimRefused': 'Your Sprinter server refused this device token.',
  'error.passkeyLimit': 'An account holds at most {max} passkeys: remove one first.',
  'error.accountDisabled': 'This account is disabled. Ask the admin of this Sprinter server.',
  'error.recoveryFailed':
    'Recovery refused: the username and code do not match, or the link is used or expired.',
  'error.signUpClosed': 'Sign-up is closed on this Sprinter server.',
  'error.signUpUnavailable': 'Sign-up opens once this Sprinter server has its admin account.',
  'error.inviteInvalid': 'Sign-up needs a valid invite link from the admin.',
  'error.usernameInvalid': 'This username is not available. Choose another.',
  'error.usernameTaken': 'This username is taken. Choose another.',
  'error.claimUnavailable': 'This Sprinter server already has its admin account.',
  'error.lastAdmin': 'The server must keep at least one enabled admin.',
  'error.lastPasskey': 'This is your only passkey: add another one before removing it.',
  'error.confirmationMismatch': 'Type your username exactly as it is to confirm.',
  'error.crossOrigin':
    'Your Sprinter server refused this request: the app is open at an address the server ' +
    'does not expect (SPRINTER_PUBLIC_ORIGIN).',
  'error.refusedThis': 'Your Sprinter server refused this.',
  'error.refusedRequest': 'Your Sprinter server refused this request.',
  'error.refusedDetail': 'Your Sprinter server refused the request: {detail}.',
  'error.refusedFields': 'Your Sprinter server refused the request: {detail} ({fields}).',
  'error.conflictDetail': 'Your Sprinter server refused this: {detail}.',
  'error.detailInvalid': 'invalid',
  'error.detailConflict': 'conflict',
  'error.storageFull':
    "Your Sprinter server's storage is full: nothing more can be stored. Tell its admin.",
  'error.notFound': 'This is no longer on your Sprinter server.',
  'error.noRoute': 'Your Sprinter server does not offer this request. Is it older than the app?',
  'error.snapshotChanged':
    'The timetable on your server was updated after this search. Search again.',
  'error.logFull': 'The outcome log on your server is full ({max} records).',
  'error.deleteOwnAccount': 'Delete your own account on the Account screen.',
  'error.tooLarge': 'Too large for your Sprinter server.',
  'error.format':
    'Your Sprinter server refused the format of this request (HTTP 415). Reload the app.',
  'error.unknownStation':
    'That station is not in the timetable on your server. Choose the stations again.',
  'error.invalidProfile': 'Your Sprinter server refused the profile: {detail}.',
  'error.rateLimited': 'Too many requests: try again {when}.',
  'error.signUpLimit': 'Too many sign-ups right now: try again {when}.',
  'error.lockedOut': 'Too many failed attempts: try again {when}.',
  'error.cannotAnswer': 'Your Sprinter server cannot answer: {detail}.',
  'error.serverProblem': 'Your Sprinter server had a problem (HTTP {status}).',
  'error.badResponse': 'Your Sprinter server sent an answer the app cannot read.',
} as const;
