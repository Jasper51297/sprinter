/** English texts: settings. Keys start with 'settings.'. */
export const settings = {
  'settings.title': 'Settings',

  'settings.account.title': 'Your account',
  'settings.account.notConnected': 'Not connected to your Sprinter server.',
  'settings.account.signedIn': 'Signed in as {username}.',
  'settings.account.signedInAdmin': 'Signed in as {username} (admin).',
  'settings.account.link': 'Account: passkeys, sessions, export, delete',
  'settings.account.admin': 'Admin: accounts, links, sign-up, audit log',
  'settings.account.privacy': 'Privacy notice',

  // Language names are written in their own language in both dictionaries.
  'settings.language.title': 'Language',
  'settings.language.auto': 'Automatic ({language})',
  'settings.language.nl': 'Nederlands',
  'settings.language.en': 'English',
  'settings.language.notKept':
    'Language changed, but this phone could not keep the choice: it applies until the app closes.',

  'settings.modes.title': 'Modes of transport',
  'settings.modes.about':
    'Searches use only the modes switched on here, for the official options, the bets and what you can do if you miss a change. The station list offers only stops they serve.',
  'settings.modes.lastOne': 'At least one mode stays on.',
  'settings.modes.notSaved': 'Not changed: {reason}',

  'settings.server.title': 'Your Sprinter server',
  'settings.server.connecting': 'Connecting…',
  'settings.server.engine': 'Routing engine',
  'settings.server.timetable': 'Timetable',
  'settings.server.delays': 'Delay history',
  'settings.server.maps': 'Station maps',
  'settings.server.live': 'Live data',
  'settings.engine.ready': 'ready',
  'settings.engine.noData': 'no timetable yet',
  'settings.engine.loading': 'loading the timetable',
  'settings.engine.warmingUp': 'starting',
  'settings.engine.failed': 'the timetable could not be loaded',
  'settings.dataset.none': 'none on the server',
  'settings.dataset.loaded': 'loaded',
  'settings.dataset.buildUnknown': 'loaded (build time unknown)',
  'settings.dataset.built': 'built {at}',
  'settings.dataset.builtAge': 'built {at} ({age})',

  'settings.learning.title': 'Learning from your outcomes',
  'settings.learning.about':
    "Your server learns your pace and a correction per platform pair from the outcomes you log. It trusts them slowly (a pair's correction is halfway after about 10 outcomes), older ones count less (half after a year), and it stays within limits: your speed ×0.7–1.4, at most 30 s off a walk. Getting off, the ticket gates, the whistle and your reserve are never shortened.",
  'settings.learning.loading': 'Loading…',
  'settings.learning.refused': 'On. {refused}',
  'settings.learning.off':
    'Off: searches use the model as it is. What was learned is kept and shown below.',
  'settings.learning.nothing':
    'On. Nothing learned yet: log how your transfers went (History shows them).',
  'settings.learning.inUse': {
    one: 'On: searches use what was learned from {used} of your {count} outcome ({effective} after ageing).',
    other:
      'On: searches use what was learned from {used} of your {count} outcomes ({effective} after ageing).',
  },
  'settings.learning.updating': 'Your server is learning from your latest changes.',
  'settings.learning.switch': 'Plan with what was learned from my outcomes',
  'settings.learning.on': 'Learning on: searches will use what was learned.',
  'settings.learning.offDone': 'Learning off: searches will use the model as it is.',
  'settings.learning.notChanged': 'Not changed: {error}',
  'settings.learning.factors': 'Your speed factors',
  'settings.learning.factorsNote':
    'The shared factor applies to profiles without outcomes of their own. Corrections per platform pair are listed in History.',
  'settings.learning.since': 'Learning from outcomes logged since {at}.',
  'settings.learning.resetGroup': 'Reset learning?',
  'settings.learning.resetConfirm': 'Reset: learn only from new outcomes',
  'settings.learning.resetDone':
    'Learning reset: only outcomes logged from now on count. Your outcomes are kept.',
  'settings.learning.reset': 'Reset learning',

  'settings.app.title': 'App',
  'settings.app.version': 'Version {version}.',
  'settings.app.install': 'Install the new version (reloads)',
  'settings.app.upToDate': 'Up to date.',
  'settings.app.privacy':
    'No analytics and no third-party servers. Your location is used only on this phone, when you tap “Use my location”, and is never sent. Sprinter needs a connection to your server: without one it cannot search.',
} as const;
