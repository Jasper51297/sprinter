/** English texts: auth. Keys start with 'auth.'. */
export const auth = {
  // Notices on the sign-in screen (auth.tsx, SignInScreen.tsx).
  'auth.signedOutNotice': 'You were signed out. Sign in again.',
  'auth.privacyLink': 'Privacy notice',
  'auth.back': 'Back',
  'auth.backToSignIn': 'Back to sign-in',
  'auth.waitingForPasskey': 'Waiting for your passkey…',
  'auth.unsupported':
    'This browser does not support passkeys. Open Sprinter in an up-to-date browser.',

  // Fields shared by sign-up, the claim and recovery.
  'auth.username': 'Username',
  'auth.usernameHelp':
    '3–24 letters, digits, - or _. No e-mail address or real name: the admin of this server can see your username, other people cannot.',
  'auth.usernameRule': 'A username has 3–24 letters, digits, - or _.',
  'auth.usernameReserved': 'This username is not available (it is reserved). Choose another.',
  'auth.passkeyName': 'Passkey name (optional)',
  'auth.passkeyNamePlaceholder': 'For example: iPhone',
  'auth.passkeyNameTooLong': 'A passkey name has at most 60 characters.',
  'auth.readPrivacy': 'Read the privacy notice',
  'auth.acceptPrivacy': 'I have read the privacy notice and accept it',

  // Sign in.
  'auth.signIn.title': 'Sign in',
  'auth.signIn.noAdmin':
    'This Sprinter server has no admin account yet, and no device token is set up to create one (SPRINTER_DEVICE_TOKEN_SHA256 on the server). Nobody can sign up until then.',
  'auth.signIn.intro':
    'Sprinter plans tight train, metro, tram and bus connections, shown as bets. Sign in with the passkey you made when you created your account (Face ID, fingerprint or your screen lock).',
  'auth.signIn.button': 'Sign in with a passkey',
  'auth.signIn.createAccount': 'Create an account',
  'auth.signIn.createAccountInvite': 'Create an account (with an invite link)',
  'auth.signIn.lostPasskey': 'Lost your passkey? Recover your account',

  // Sign up.
  'auth.signUp.title': 'Create an account',
  'auth.signUp.acceptPrivacy': 'Accept the privacy notice to create an account.',
  'auth.signUp.closed': 'Sign-up is closed on this Sprinter server.',
  'auth.signUp.unavailable': 'Sign-up opens once this Sprinter server has its admin account.',
  'auth.signUp.inviteIncomplete':
    'This invite link is incomplete. Copy the whole link from the message you were sent.',
  'auth.signUp.inviteNeeded':
    'Sign-up on this Sprinter server needs an invite link from its admin. Open the link you were sent.',
  'auth.signUp.invited': 'You were invited: this link works once.',
  'auth.signUp.intro':
    'Your account gets a passkey on this device instead of a password, and 8 recovery codes in case you lose it.',
  'auth.signUp.button': 'Create account with a passkey',

  // Recovery.
  'auth.recover.title': 'Recover your account',
  'auth.recover.intro':
    'Recovery lets you add a new passkey, nothing else, within 15 minutes. Adding it signs out every other session of your account.',
  'auth.recover.typeCode': 'Type one of your recovery codes.',
  'auth.recover.codeMismatch': 'This username and recovery code do not match.',
  'auth.recover.linkIncomplete':
    'This recovery link is incomplete. Copy the whole link from the message you were sent, or use a recovery code.',
  'auth.recover.linkOpened':
    'You opened a recovery link. It works once, and lets whoever uses it add a passkey to the account it was made for. The next screen names that account: use the link only if it is yours.',
  'auth.recover.linkRefused':
    'This recovery link does not work: it was used, has expired or is unknown.',
  'auth.recover.useLink': 'Use this recovery link',
  'auth.recover.code': 'Recovery code',
  'auth.recover.codeHelp': 'Each code works once.',
  'auth.recover.button': 'Recover',
  'auth.recover.noCodes': 'No codes left? Ask the admin of this server for a recovery link.',

  // The claim of the first admin account.
  'auth.claim.title': 'Create your admin account',
  'auth.claim.intro':
    "This Sprinter server has no admin account yet. The first account is created with the server's device token and becomes its admin: it decides who may sign up. It also gets the outcomes and the learning setting the server already holds.",
  'auth.claim.looking': 'Looking for a device token on this phone…',
  'auth.claim.phoneToken':
    'This phone holds the device token of the earlier Sprinter app. It is used for this, then deleted from the phone.',
  'auth.claim.otherToken': 'Use a different token',
  'auth.claim.token': 'Device token',
  'auth.claim.tokenHelp':
    'The token whose SHA-256 is SPRINTER_DEVICE_TOKEN_SHA256 on the server. It is not stored on this phone.',
  'auth.claim.tokenInvalid':
    'That does not look like a device token (16–256 letters, digits or -._~+/=).',
  'auth.claim.acceptPrivacy': 'Accept the privacy notice to create the account.',
  'auth.claim.profiles': 'Your edited profiles on this phone ({profiles}) go with the account.',
  'auth.claim.button': 'Create admin account with a passkey',

  // A recovery session.
  'auth.recovery.title': 'Add a new passkey',
  'auth.recovery.recovering': 'Recovering the account {username}.',
  'auth.recovery.notYours':
    'Not yours? Cancel: a passkey added here signs you in to that account, and everything you log goes into it.',
  'auth.recovery.notMine': 'Not my account: cancel',
  'auth.recovery.intro':
    'Add a new passkey on this device to get back into the account. This signs out every other session of the account. You have 15 minutes.',
  'auth.recovery.add': 'Add passkey',
  'auth.recovery.cancelSignOut': 'Cancel and sign out',
  'auth.recovery.cancelled': 'Recovery cancelled.',

  // A sign-up or recovery link opened while signed in.
  'auth.link.title': 'You are signed in',
  'auth.link.anonymous': 'Sign-up and recovery are for people who are not signed in.',
  'auth.link.signedIn':
    'You are signed in as {username}. Sign-up and recovery links are for people who are not signed in.',
  'auth.link.toSearch': 'Go to search',

  // Recovery codes, shown once (components/RecoveryCodes.tsx).
  'auth.codes.ready': 'Your account is ready',
  'auth.codes.newTitle': 'New recovery codes',
  'auth.codes.intro':
    'Keep these recovery codes somewhere safe, away from this phone (a password manager, or on paper). If you lose your passkeys, one code and your username let you add a new passkey. Each code works once. They are shown only now.',
  'auth.codes.earlierVoid': 'Your earlier recovery codes no longer work.',
  'auth.codes.list': 'Recovery codes',
  'auth.codes.copy': 'Copy codes',
  'auth.codes.saved': 'I saved them',
  'auth.codes.copied': 'Copied. Paste them somewhere safe, then clear your clipboard.',
  'auth.codes.copyRefused': 'Copying is not allowed here: write the codes down instead.',

  // The step-up dialog (components/StepUpDialog.tsx, auth.tsx, engine/session.ts).
  'auth.stepUp.title': 'Confirm it is you',
  'auth.stepUp.text':
    'To {actions}, Sprinter needs a fresh check with your passkey. It stays valid for 5 minutes.',
  'auth.stepUp.and': ', and to ',
  'auth.stepUp.checking': 'Checking…',
  'auth.stepUp.confirm': 'Confirm with passkey',
  'auth.stepUp.cancel': 'Cancel',
  'auth.stepUp.cancelled': 'It needs a check with your passkey first.',
  'auth.stepUp.expired': 'The passkey check was not confirmed in time. Try again.',
  'auth.stepUp.closed': 'The passkey check was closed.',
  'auth.tapAgain': 'Passkey check done. Tap the button again to make the new passkey.',
  // What a request waiting for the step-up is for ("To add a passkey, …").
  'auth.action.addPasskey': 'add a passkey',
  'auth.action.removePasskey': 'remove a passkey',
  'auth.action.newRecoveryCodes': 'make new recovery codes',
  'auth.action.deleteOwnAccount': 'delete your account',
  'auth.action.accounts': 'show the accounts',
  'auth.action.setDisabled': 'disable or enable an account',
  'auth.action.setRole': 'change who is an admin',
  'auth.action.deleteAccount': 'delete an account',
  'auth.action.recoveryLink': 'create a recovery link',
  'auth.action.invite': 'create an invite link',
  'auth.action.links': 'show the links',
  'auth.action.revokeLink': 'revoke a link',
  'auth.action.signUpSettings': 'show the sign-up settings',
  'auth.action.setSignUpSettings': 'change the sign-up settings',
  'auth.action.audit': 'show the audit log',
  'auth.action.goOn': 'go on',

  // The browser's passkey dialog (engine/passkey.ts).
  'auth.passkey.cancelled': 'The passkey request was cancelled or timed out.',
  'auth.passkey.alreadyHeld': 'This device already holds a passkey for this account.',
  'auth.passkey.notUsableHere': 'This passkey cannot be used here.',
  'auth.passkey.wrongAddress':
    'Passkeys do not work at this address. Open Sprinter at the address its server is set up for.',
  'auth.passkey.notSupported':
    'This device cannot make the kind of passkey Sprinter needs (one that signs in without a username and is protected by your screen lock).',
  'auth.passkey.notMade': 'The passkey could not be made.',
  'auth.passkey.notUsed': 'The passkey could not be used.',
  'auth.passkey.badOptions': 'Your Sprinter server sent passkey options the app cannot read.',
} as const;
