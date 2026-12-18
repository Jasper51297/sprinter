/** Nederlandse teksten: auth. Same keys and placeholders as `../en/auth.ts`. */
import type { Translation } from '../types.ts';
import type { auth as en } from '../en/auth.ts';

export const auth = {
  'auth.signedOutNotice': 'Je bent uitgelogd. Log opnieuw in.',
  'auth.privacyLink': 'Privacyverklaring',
  'auth.back': 'Terug',
  'auth.backToSignIn': 'Terug naar inloggen',
  'auth.waitingForPasskey': 'Wachten op je toegangssleutel…',
  'auth.unsupported':
    'Deze browser ondersteunt geen toegangssleutels. Open Sprinter in een recente browser.',

  'auth.username': 'Gebruikersnaam',
  'auth.usernameHelp':
    '3–24 letters, cijfers, - of _. Geen e-mailadres of echte naam: de beheerder van deze server kan je gebruikersnaam zien, anderen niet.',
  'auth.usernameRule': 'Een gebruikersnaam heeft 3–24 letters, cijfers, - of _.',
  'auth.usernameReserved':
    'Deze gebruikersnaam is niet beschikbaar (hij is gereserveerd). Kies een andere.',
  'auth.passkeyName': 'Naam van de toegangssleutel (niet verplicht)',
  'auth.passkeyNamePlaceholder': 'Bijvoorbeeld: iPhone',
  'auth.passkeyNameTooLong': 'De naam van een toegangssleutel heeft hooguit 60 tekens.',
  'auth.readPrivacy': 'Lees de privacyverklaring',
  'auth.acceptPrivacy': 'Ik heb de privacyverklaring gelezen en ga ermee akkoord',

  'auth.signIn.title': 'Inloggen',
  'auth.signIn.noAdmin':
    'Deze Sprinter-server heeft nog geen beheerdersaccount, en er is geen apparaattoken ingesteld om er een te maken (SPRINTER_DEVICE_TOKEN_SHA256 op de server). Tot die tijd kan niemand een account aanmaken.',
  'auth.signIn.intro':
    'Sprinter zoekt krappe trein-, metro-, tram- en busverbindingen en laat elke verbinding zien als een gok. Log in met de toegangssleutel die je maakte toen je je account aanmaakte (Face ID, vingerafdruk of je schermvergrendeling).',
  'auth.signIn.button': 'Inloggen met een toegangssleutel',
  'auth.signIn.createAccount': 'Account aanmaken',
  'auth.signIn.createAccountInvite': 'Account aanmaken (met een uitnodigingslink)',
  'auth.signIn.lostPasskey': 'Toegangssleutel kwijt? Herstel je account',

  'auth.signUp.title': 'Account aanmaken',
  'auth.signUp.acceptPrivacy': 'Ga akkoord met de privacyverklaring om een account aan te maken.',
  'auth.signUp.closed': 'Op deze Sprinter-server kun je geen account aanmaken.',
  'auth.signUp.unavailable':
    'Je kunt een account aanmaken zodra deze Sprinter-server een beheerdersaccount heeft.',
  'auth.signUp.inviteIncomplete':
    'Deze uitnodigingslink is onvolledig. Kopieer de hele link uit het bericht dat je kreeg.',
  'auth.signUp.inviteNeeded':
    'Op deze Sprinter-server heb je een uitnodigingslink van de beheerder nodig om een account aan te maken. Open de link die je kreeg.',
  'auth.signUp.invited': 'Je bent uitgenodigd: deze link werkt één keer.',
  'auth.signUp.intro':
    'Je account krijgt een toegangssleutel op dit apparaat in plaats van een wachtwoord, en 8 herstelcodes voor als je die toegangssleutel kwijtraakt.',
  'auth.signUp.button': 'Account aanmaken met een toegangssleutel',

  'auth.recover.title': 'Je account herstellen',
  'auth.recover.intro':
    'Met herstel kun je binnen 15 minuten een nieuwe toegangssleutel toevoegen, verder niets. Zodra je die toevoegt, worden alle andere sessies van je account uitgelogd.',
  'auth.recover.typeCode': 'Typ een van je herstelcodes.',
  'auth.recover.codeMismatch': 'Deze gebruikersnaam en herstelcode horen niet bij elkaar.',
  'auth.recover.linkIncomplete':
    'Deze herstellink is onvolledig. Kopieer de hele link uit het bericht dat je kreeg, of gebruik een herstelcode.',
  'auth.recover.linkOpened':
    'Je hebt een herstellink geopend. Die werkt één keer, en wie hem gebruikt, kan een toegangssleutel toevoegen aan het account waarvoor hij is gemaakt. Het volgende scherm noemt dat account: gebruik de link alleen als het jouw account is.',
  'auth.recover.linkRefused':
    'Deze herstellink werkt niet: hij is al gebruikt, is verlopen of is onbekend.',
  'auth.recover.useLink': 'Deze herstellink gebruiken',
  'auth.recover.code': 'Herstelcode',
  'auth.recover.codeHelp': 'Elke code werkt één keer.',
  'auth.recover.button': 'Herstellen',
  'auth.recover.noCodes': 'Geen codes meer? Vraag de beheerder van deze server om een herstellink.',

  'auth.claim.title': 'Je beheerdersaccount aanmaken',
  'auth.claim.intro':
    'Deze Sprinter-server heeft nog geen beheerdersaccount. Het eerste account maak je met het apparaattoken van de server, en dat account wordt de beheerder: het bepaalt wie een account mag aanmaken. Het krijgt ook de uitkomsten en de leerinstelling die de server al heeft.',
  'auth.claim.looking': 'Zoeken naar een apparaattoken op deze telefoon…',
  'auth.claim.phoneToken':
    'Deze telefoon heeft het apparaattoken van de eerdere Sprinter-app. Het wordt hiervoor gebruikt en daarna van de telefoon verwijderd.',
  'auth.claim.otherToken': 'Een ander token gebruiken',
  'auth.claim.token': 'Apparaattoken',
  'auth.claim.tokenHelp':
    'Het token waarvan de SHA-256 als SPRINTER_DEVICE_TOKEN_SHA256 op de server staat. Het wordt niet op deze telefoon bewaard.',
  'auth.claim.tokenInvalid': 'Dat lijkt geen apparaattoken (16–256 letters, cijfers of -._~+/=).',
  'auth.claim.acceptPrivacy': 'Ga akkoord met de privacyverklaring om het account aan te maken.',
  'auth.claim.profiles':
    'Je aangepaste profielen op deze telefoon ({profiles}) gaan mee naar het account.',
  'auth.claim.button': 'Beheerdersaccount aanmaken met een toegangssleutel',

  'auth.recovery.title': 'Een nieuwe toegangssleutel toevoegen',
  'auth.recovery.recovering': 'Je herstelt het account {username}.',
  'auth.recovery.notYours':
    'Niet van jou? Annuleer: met een toegangssleutel die je hier toevoegt, log je in op dat account, en alles wat je vastlegt komt daarin terecht.',
  'auth.recovery.notMine': 'Niet mijn account: annuleren',
  'auth.recovery.intro':
    'Voeg op dit apparaat een nieuwe toegangssleutel toe om weer in het account te komen. Daarmee worden alle andere sessies van het account uitgelogd. Je hebt 15 minuten.',
  'auth.recovery.add': 'Toegangssleutel toevoegen',
  'auth.recovery.cancelSignOut': 'Annuleren en uitloggen',
  'auth.recovery.cancelled': 'Herstel geannuleerd.',

  'auth.link.title': 'Je bent ingelogd',
  'auth.link.anonymous': 'Een account aanmaken of herstellen kan alleen als je niet bent ingelogd.',
  'auth.link.signedIn':
    'Je bent ingelogd als {username}. Links om een account aan te maken of te herstellen zijn voor mensen die niet zijn ingelogd.',
  'auth.link.toSearch': 'Naar zoeken',

  'auth.codes.ready': 'Je account is klaar',
  'auth.codes.newTitle': 'Nieuwe herstelcodes',
  'auth.codes.intro':
    'Bewaar deze herstelcodes op een veilige plek, niet op deze telefoon (in een wachtwoordbeheerder of op papier). Raak je je toegangssleutels kwijt, dan kun je met één code en je gebruikersnaam een nieuwe toegangssleutel toevoegen. Elke code werkt één keer. Je ziet ze alleen nu.',
  'auth.codes.earlierVoid': 'Je eerdere herstelcodes werken niet meer.',
  'auth.codes.list': 'Herstelcodes',
  'auth.codes.copy': 'Codes kopiëren',
  'auth.codes.saved': 'Ik heb ze bewaard',
  'auth.codes.copied': 'Gekopieerd. Plak ze op een veilige plek en maak daarna je klembord leeg.',
  'auth.codes.copyRefused': 'Kopiëren kan hier niet: schrijf de codes op.',

  'auth.stepUp.title': 'Bevestig dat jij het bent',
  'auth.stepUp.text':
    'Om {actions} heeft Sprinter een nieuwe controle met je toegangssleutel nodig. Die blijft 5 minuten geldig.',
  'auth.stepUp.and': ' en om ',
  'auth.stepUp.checking': 'Controleren…',
  'auth.stepUp.confirm': 'Bevestigen met toegangssleutel',
  'auth.stepUp.cancel': 'Annuleren',
  'auth.stepUp.cancelled': 'Daarvoor is eerst een controle met je toegangssleutel nodig.',
  'auth.stepUp.expired':
    'De controle met je toegangssleutel is niet op tijd bevestigd. Probeer het opnieuw.',
  'auth.stepUp.closed': 'De controle met je toegangssleutel is gesloten.',
  'auth.tapAgain':
    'Controle gelukt. Tik nog een keer op de knop om de nieuwe toegangssleutel te maken.',
  'auth.action.addPasskey': 'een toegangssleutel toe te voegen',
  'auth.action.removePasskey': 'een toegangssleutel te verwijderen',
  'auth.action.newRecoveryCodes': 'nieuwe herstelcodes te maken',
  'auth.action.deleteOwnAccount': 'je account te verwijderen',
  'auth.action.accounts': 'de accounts te tonen',
  'auth.action.setDisabled': 'een account uit of in te schakelen',
  'auth.action.setRole': 'te wijzigen wie beheerder is',
  'auth.action.deleteAccount': 'een account te verwijderen',
  'auth.action.recoveryLink': 'een herstellink te maken',
  'auth.action.invite': 'een uitnodigingslink te maken',
  'auth.action.links': 'de links te tonen',
  'auth.action.revokeLink': 'een link in te trekken',
  'auth.action.signUpSettings': 'de instellingen voor nieuwe accounts te tonen',
  'auth.action.setSignUpSettings': 'de instellingen voor nieuwe accounts te wijzigen',
  'auth.action.audit': 'het auditlogboek te tonen',
  'auth.action.goOn': 'verder te gaan',

  'auth.passkey.cancelled': 'Het verzoek voor de toegangssleutel is geannuleerd of verlopen.',
  'auth.passkey.alreadyHeld': 'Dit apparaat heeft al een toegangssleutel voor dit account.',
  'auth.passkey.notUsableHere': 'Deze toegangssleutel kun je hier niet gebruiken.',
  'auth.passkey.wrongAddress':
    'Toegangssleutels werken niet op dit adres. Open Sprinter op het adres waarvoor de server is ingesteld.',
  'auth.passkey.notSupported':
    'Dit apparaat kan niet het soort toegangssleutel maken dat Sprinter nodig heeft (een die inlogt zonder gebruikersnaam en beveiligd is met je schermvergrendeling).',
  'auth.passkey.notMade': 'De toegangssleutel kon niet worden gemaakt.',
  'auth.passkey.notUsed': 'De toegangssleutel kon niet worden gebruikt.',
  'auth.passkey.badOptions':
    'Je Sprinter-server stuurde gegevens voor de toegangssleutel die de app niet kan lezen.',
} as const satisfies Translation<typeof en>;
