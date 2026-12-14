/** Nederlandse teksten: common. Same keys and placeholders as `../en/common.ts`. */
import type { Translation } from '../types.ts';
import type { common as en } from '../en/common.ts';

export const common = {
  'time.seconds': '{n} s',
  'time.minutes': '{n} min',
  'time.hoursMinutes': '{h} u {mm} min',
  'time.signedSeconds': '{sign}{n} s',
  'time.signedMinutes': '{sign}{n} min',
  'time.justNow': 'zojuist',
  'time.minutesOld': '{n} min oud',
  'time.hoursOld': '{n} uur oud',
  'time.daysOld': { one: '{count} dag oud', other: '{count} dagen oud' },
  'time.secondsOld': '{n} s oud',
  'time.today': 'Vandaag',
  'time.tomorrow': 'Morgen',

  'app.name': 'Sprinter',
  'app.starting': 'Sprinter start…',
  'app.signedInAs': 'Ingelogd als {username}',
  'app.signedInAsAdmin': 'Ingelogd als {username} (beheerder)',
  'app.noStorage':
    'Sprinter kan in deze browser geen gegevens bewaren (privémodus?). Sprinter heeft lokale opslag nodig voor je laatste zoekopdracht.',
  'app.storageFailed': 'Sprinter kon de opslag op deze telefoon niet openen.',
  'app.signedOutDone': 'Uitgelogd.',
  'app.accountDeleted': 'Je account en al je gegevens zijn verwijderd.',
  'app.profileNotChanged': 'Profiel niet gewijzigd: {reason}',
  'app.crashed': 'Er ging iets mis in de app. Laad opnieuw om het nog eens te proberen.',
  'app.reload': 'Opnieuw laden',
  'app.updateReady': 'Er staat een nieuwe versie van Sprinter klaar.',
  'app.updateReload': 'Opnieuw laden en bijwerken',
  'app.skipToContent': 'Naar de inhoud',
  'nav.label': 'Hoofdmenu',
  'nav.search': 'Zoeken',
  'nav.results': 'Resultaten',
  'nav.history': 'Geschiedenis',
  'nav.profiles': 'Profielen',
  'nav.settings': 'Instellingen',
  'footer.data':
    'Dienstregelingen: GTFS-NL van OVapi, uit gegevens van NDOV Loket (CC0). Vertragingshistorie: {rdt} (CC BY 4.0). Stationskaarten: © {osm} (ODbL).',
  'footer.osm': 'OpenStreetMap-bijdragers',
  'footer.estimates':
    'De overstapschattingen zijn van Sprinter zelf en zijn geen informatie van NS.',
  'header.dataset': '{name}: {age}',
  'header.datasetNone': '{name}: geen',
  'header.datasetAgeUnknown': '{name}: leeftijd onbekend',
  'header.timetable': 'Dienstregeling',
  'header.delays': 'Vertragingen',
  'header.maps': 'Stationskaarten: {state}',
  'header.mapsLoaded': 'geladen',
  'header.mapsNone': 'geen',
  'header.connecting': 'Verbinden met je Sprinter-server…',
  'header.notConnected': 'Nog niet verbonden.',
  'header.liveUnknown': 'Live: onbekend',
  'install.title': 'Zet Sprinter op je beginscherm',
  'install.text':
    'Tik in Safari op de deelknop en kies ‘Zet op beginscherm’. Sprinter opent dan schermvullend, als een app. Daar moet je misschien nog een keer inloggen.',
  'install.dismiss': 'Begrepen',
  'common.tryAgain': 'Opnieuw proberen',
  'common.trying': 'Bezig…',
  'common.cancel': 'Annuleren',
  'common.close': 'Sluiten',

  'error.app': 'Er ging iets mis in de app. Probeer het opnieuw.',
  'error.offline': 'Offline: Sprinter heeft een verbinding met je server nodig.',
  'error.noConnection': 'Geen verbinding met je Sprinter-server.',
  'error.timeout': 'Geen verbinding met je Sprinter-server. Die gaf binnen {s} s geen antwoord.',
  'error.proxy':
    'Geen verbinding met je Sprinter-server. De proxy die ervoor staat kreeg geen antwoord.',
  'error.signedOut': 'Je bent uitgelogd. Log opnieuw in.',
  'error.accountChanged':
    'In een ander tabblad of venster is deze browser met een ander account ingelogd. Sprinter schakelt daarnaar over.',
  'error.retryLater': 'later',
  'error.retrySeconds': 'over {n} s',
  'error.retryMinutes': 'over {n} min',
  'error.noData':
    'Je Sprinter-server heeft nog geen dienstregeling. De worker maakt er een zodra hij voor het eerst start; probeer het over een paar minuten opnieuw.',
  'error.warmingUp':
    'Je Sprinter-server start zijn routeplanner. Probeer het over een paar seconden opnieuw.',
  'error.busy': 'Je Sprinter-server heeft het druk. Probeer het zo opnieuw.',
  'error.calibrationPending':
    'Je Sprinter-server rekent nog uit wat hij van je uitkomsten heeft geleerd.',
  'error.stepUpRequired': 'Bevestig eerst met je toegangssleutel.',
  'error.recoveryOnly':
    'Met deze herstelsessie kun je alleen een nieuwe toegangssleutel toevoegen.',
  'error.adminOnly': 'Alleen een beheerder kan dit doen.',
  'error.passkeyRejected': 'Deze toegangssleutel is niet geaccepteerd.',
  'error.challengeExpired':
    'Het verzoek voor je toegangssleutel is verlopen. Tik op de knop om opnieuw te beginnen.',
  'error.claimRefused': 'Je Sprinter-server weigerde dit apparaattoken.',
  'error.passkeyLimit': 'Een account heeft hooguit {max} toegangssleutels: verwijder er eerst een.',
  'error.accountDisabled':
    'Dit account is uitgeschakeld. Vraag de beheerder van deze Sprinter-server.',
  'error.recoveryFailed':
    'Herstel geweigerd: de gebruikersnaam en de code passen niet bij elkaar, of de link is al gebruikt of verlopen.',
  'error.signUpClosed': 'Op deze Sprinter-server kun je geen account aanmaken.',
  'error.signUpUnavailable':
    'Je kunt een account aanmaken zodra deze Sprinter-server een beheerdersaccount heeft.',
  'error.inviteInvalid':
    'Om een account aan te maken heb je een geldige uitnodigingslink van de beheerder nodig.',
  'error.usernameInvalid': 'Deze gebruikersnaam is niet beschikbaar. Kies een andere.',
  'error.usernameTaken': 'Deze gebruikersnaam is al in gebruik. Kies een andere.',
  'error.claimUnavailable': 'Deze Sprinter-server heeft al een beheerdersaccount.',
  'error.lastAdmin': 'De server moet minstens één ingeschakelde beheerder houden.',
  'error.lastPasskey':
    'Dit is je enige toegangssleutel: voeg eerst een andere toe voordat je deze verwijdert.',
  'error.confirmationMismatch': 'Typ ter bevestiging je gebruikersnaam precies zoals hij is.',
  'error.crossOrigin':
    'Je Sprinter-server weigerde dit verzoek: de app is geopend op een adres dat de server niet verwacht (SPRINTER_PUBLIC_ORIGIN).',
  'error.refusedThis': 'Je Sprinter-server weigerde dit.',
  'error.refusedRequest': 'Je Sprinter-server weigerde dit verzoek.',
  'error.refusedDetail': 'Je Sprinter-server weigerde het verzoek: {detail}.',
  'error.refusedFields': 'Je Sprinter-server weigerde het verzoek: {detail} ({fields}).',
  'error.conflictDetail': 'Je Sprinter-server weigerde dit: {detail}.',
  'error.detailInvalid': 'ongeldig',
  'error.detailConflict': 'conflict',
  'error.storageFull':
    'De opslag van je Sprinter-server is vol: er kan niets meer bij. Laat het de beheerder weten.',
  'error.notFound': 'Dit staat niet meer op je Sprinter-server.',
  'error.noRoute': 'Je Sprinter-server kent dit verzoek niet. Is de server ouder dan de app?',
  'error.snapshotChanged':
    'De dienstregeling op je server is na deze zoekopdracht bijgewerkt. Zoek opnieuw.',
  'error.logFull': 'Het logboek met uitkomsten op je server is vol ({max} uitkomsten).',
  'error.deleteOwnAccount': 'Je eigen account verwijder je in het scherm Account.',
  'error.tooLarge': 'Te groot voor je Sprinter-server.',
  'error.format':
    'Je Sprinter-server weigerde de vorm van dit verzoek (HTTP 415). Laad de app opnieuw.',
  'error.unknownStation':
    'Dat station staat niet in de dienstregeling op je server. Kies de stations opnieuw.',
  'error.invalidProfile': 'Je Sprinter-server weigerde het profiel: {detail}.',
  'error.rateLimited': 'Te veel verzoeken: probeer het {when} opnieuw.',
  'error.signUpLimit': 'Er worden nu te veel accounts aangemaakt: probeer het {when} opnieuw.',
  'error.lockedOut': 'Te veel mislukte pogingen: probeer het {when} opnieuw.',
  'error.cannotAnswer': 'Je Sprinter-server kan geen antwoord geven: {detail}.',
  'error.serverProblem': 'Je Sprinter-server had een probleem (HTTP {status}).',
  'error.badResponse': 'Je Sprinter-server stuurde een antwoord dat de app niet kan lezen.',
} as const satisfies Translation<typeof en>;
