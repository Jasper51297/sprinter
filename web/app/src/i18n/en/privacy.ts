/** English texts: privacy. Keys start with 'privacy.'. */
export const privacy = {
  'privacy.title': 'Privacy notice',
  'privacy.backToSettings': 'Back to Settings',
  'privacy.days': { one: '{count} day', other: '{count} days' },
  'privacy.periodServer': 'the period this server sets',
  'privacy.someTime': 'some time',
  'privacy.afterPeriod': 'after the period this server sets',

  'privacy.who.title': 'Who is responsible',
  'privacy.who.text':
    'This Sprinter server is run by {name}. For questions about your data, contact {contact}. Sprinter is not made or run by NS or any other transport operator.',

  'privacy.stored.title': 'What is stored with your account',
  'privacy.stored.account':
    'Your username, a random account id, your role, when you created the account and accepted this notice, and the last day you used Sprinter (the day only, not the time).',
  'privacy.stored.passkeys':
    'Your passkeys: their public key, the name you gave them, when they were added and last used, and whether they are synced. The private key never leaves your device.',
  'privacy.stored.sessions':
    "Your sessions: a hash of each session's secret, when it started, was last used and ends. The secret itself is a cookie in your browser that the app cannot read.",
  'privacy.stored.codes': 'Your recovery codes, as hashes only.',
  'privacy.stored.profiles':
    'Your four mobility profiles, the one you search with, and your learning setting.',
  'privacy.stored.favourites':
    'Your favourite journeys (their from and to stations, in your order, with the names you give them), and whether you have seen the introduction.',
  'privacy.stored.outcomes':
    'The outcomes you log: which change you made, at which station and platforms, between which trains, on which day and time, how it went, the seconds you give, and what Sprinter predicted.',
  'privacy.stored.audit':
    'Audit entries about your account (when, which account did what to it, such as an admin disabling it), with random ids, never journeys.',
  'privacy.stored.learning':
    "What Sprinter learns from your outcomes (your pace, corrections per platform pair) is worked out in the server's memory and only used for your own searches.",

  'privacy.notStored.title': 'What is not stored',
  'privacy.notStored.journeys':
    'The journeys you search for: the server plans them and forgets them once it has answered. They are never logged.',
  'privacy.notStored.personal':
    'No e-mail address, real name, phone number or location. No analytics or trackers.',
  'privacy.notStored.address':
    "Your network address is used, in memory only, to limit sign-ups and failed attempts (for at most an hour). Sprinter's own logs never hold addresses, usernames or journeys. The proxy in front of the server: {proxyLogs}.",
  'privacy.notStored.location':
    '“Use my location” works out the nearest station on your phone: your location is never sent to the server, and never stored.',
  'privacy.notStored.phone':
    'On this phone, Sprinter keeps your latest search result and the stations of your latest searches, so they survive a restart; signing out removes them. It also keeps the language you chose and whether you closed the install hint.',

  'privacy.howLong.title': 'How long',
  'privacy.howLong.account':
    'Your account and everything above: until you delete it, an admin deletes it, or it has not been used for {inactive}.',
  'privacy.howLong.session':
    'A session ends {idle} after its last use and at the latest {max} after it began.',
  'privacy.howLong.audit': 'Audit entries about your account: {audit}.',
  'privacy.howLong.backups':
    'Deleted data is removed from the database at once; backups of the server keep it until they are deleted: {backups}.',

  'privacy.admin.title': 'What an admin can do',
  'privacy.admin.text':
    'An admin of this server sees account details only (username, when it was created and last used, and how many outcomes, passkeys and sessions it has), never your journeys or outcomes. An admin can disable or delete an account, and can create a recovery link for any account: whoever opens that link can add a passkey to the account and sign in to it. Each use of a recovery link, and every admin action on your account, is listed under "Recent security events" on your Account screen.',

  'privacy.choice.title': 'Your data, your choice',
  'privacy.choice.text':
    'On the Account screen you can download everything the server holds about you (export) and delete your account with all its data at once. You can edit your profiles and delete outcomes yourself. You may also complain to the Dutch data protection authority (Autoriteit Persoonsgegevens).',

  'privacy.safety.title': 'Safety',
  'privacy.safety.text':
    "Running between platforms is at your own risk. Mind other people, stairs and the platform edge, and never force a closing door. Sprinter's bets, chances and walking times are Sprinter's own estimates, not NS information, and no operator guarantees these connections.",
} as const;
