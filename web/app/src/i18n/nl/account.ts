/** Nederlandse teksten: account. Same keys and placeholders as `../en/account.ts`. */
import type { Translation } from '../types.ts';
import type { account as en } from '../en/account.ts';

export const account = {
  'account.title': 'Account',
  'account.unreachable': 'Je Sprinter-server is niet bereikbaar.',
  'account.signedInAs': 'Ingelogd als {username}. Account aangemaakt op {created}.',
  'account.signedInAsAdmin':
    'Ingelogd als {username} (beheerder). Account aangemaakt op {created}.',
  'account.signOut': 'Uitloggen',
  'account.notSignedOut': 'Niet uitgelogd: {reason}',
  'account.loading': 'Laden…',
  'account.notDone': 'Niet gelukt: {reason}',
  'account.cancel': 'Annuleren',

  'account.passkeys.title': 'Toegangssleutels',
  'account.passkeys.unnamed': 'Toegangssleutel',
  'account.passkeys.nameTooLong': 'De naam van een toegangssleutel heeft hooguit 60 tekens.',
  'account.passkeys.nameLength': 'De naam van een toegangssleutel heeft 1 tot 60 tekens.',
  'account.passkeys.added': 'Toegangssleutel "{name}" toegevoegd.',
  'account.passkeys.renamed': 'Naam gewijzigd in "{name}".',
  'account.passkeys.removed': 'Toegangssleutel "{name}" verwijderd.',
  'account.passkeys.list': 'Je toegangssleutels',
  'account.passkeys.details': 'Toegevoegd op {added} · laatst gebruikt: {lastUsed} · {where}',
  'account.passkeys.never': 'nooit',
  'account.passkeys.synced': 'gesynchroniseerd met je andere apparaten',
  'account.passkeys.oneDevice': 'alleen op één apparaat',
  'account.passkeys.newName': 'Nieuwe naam voor {name}',
  'account.passkeys.saveName': 'Naam opslaan',
  'account.passkeys.removeQuestion': '{name} verwijderen?',
  'account.passkeys.removeNamed': '{name} verwijderen',
  'account.passkeys.keep': 'Behouden',
  'account.passkeys.renameNamed': 'Naam van {name} wijzigen',
  'account.passkeys.rename': 'Naam wijzigen',
  'account.passkeys.remove': 'Verwijderen',
  'account.passkeys.onlyOne':
    'Dit is je enige toegangssleutel: voeg er eerst nog een toe, dan kun je deze verwijderen.',
  'account.passkeys.limit':
    'Een account heeft hooguit {max} toegangssleutels: verwijder er een om een nieuwe toe te voegen.',
  'account.passkeys.newLabel': 'Naam van de nieuwe toegangssleutel (niet verplicht)',
  'account.passkeys.example': 'Bijvoorbeeld: laptop',
  'account.passkeys.add': 'Toegangssleutel toevoegen',

  'account.sessions.title': 'Waar je bent ingelogd',
  'account.sessions.thisBrowser': 'Deze browser',
  'account.sessions.other': 'Een andere browser of een ander apparaat',
  'account.sessions.details':
    'Ingelogd op {created} · laatst gebruikt: {lastUsed} · verloopt uiterlijk {ends}',
  'account.sessions.detailsRecovery':
    'Ingelogd op {created} · laatst gebruikt: {lastUsed} · verloopt uiterlijk {ends} · alleen voor herstel',
  'account.sessions.endedOne': 'Die sessie is uitgelogd.',
  'account.sessions.signOutThere': 'Daar uitloggen',
  'account.sessions.endedOthers': 'Alle andere sessies zijn uitgelogd.',
  'account.sessions.signOutOthers': 'Overal anders uitloggen',
  'account.sessions.cap':
    'Een account heeft hooguit {max} sessies: log je nog een keer in, dan stopt de oudste.',

  'account.codes.title': 'Herstelcodes',
  'account.codes.about':
    'Met een herstelcode en je gebruikersnaam voeg je een nieuwe toegangssleutel toe als je de jouwe kwijt bent. Nieuwe codes vervangen alle eerdere.',
  'account.codes.ask': 'Nieuwe herstelcodes maken?',
  'account.codes.confirm': 'Nieuwe codes maken (de oude werken dan niet meer)',
  'account.codes.new': 'Nieuwe herstelcodes',

  'account.events.title': 'Recente beveiligingsgebeurtenissen',
  'account.events.about':
    'Bekijk deze na een herstel: een beheerder kan voor elk account een herstellink maken, en elk gebruik daarvan staat hier.',
  'account.events.none': 'Nog geen beveiligingsgebeurtenissen.',
  'account.events.list': 'Beveiligingsgebeurtenissen',
  'account.events.older': 'Oudere gebeurtenissen',
  'account.event.withActor': '{event} {actor}',
  'account.event.accountCreated': 'Account aangemaakt',
  'account.event.accountClaimed': 'Beheerdersaccount geclaimd',
  'account.event.accountDisabled': 'Account uitgeschakeld',
  'account.event.accountEnabled': 'Account ingeschakeld',
  'account.event.roleGranted': 'Beheerder gemaakt',
  'account.event.roleRevoked': 'Geen beheerder meer',
  'account.event.passkeyAdded': 'Toegangssleutel toegevoegd',
  'account.event.passkeyRenamed': 'Naam van toegangssleutel gewijzigd',
  'account.event.passkeyRemoved': 'Toegangssleutel verwijderd',
  'account.event.recoveryCodeUsed': 'Herstelcode gebruikt',
  'account.event.recoveryLinkUsed':
    'Herstellink (gemaakt door een beheerder) gebruikt om een toegangssleutel toe te voegen',
  'account.event.recoveryCodesReplaced': 'Nieuwe herstelcodes gemaakt',
  'account.event.recoveryLinkCreated': 'Herstellink gemaakt voor dit account',
  'account.event.linkRevoked': 'Herstellink ingetrokken',
  'account.event.sessionEnded': 'Sessie uitgelogd',
  'account.event.sessionsEnded': 'Sessies uitgelogd',
  'account.actor.you': 'door jou',
  'account.actor.admin': 'door een beheerder',
  'account.actor.system': 'door de server',

  'account.data.title': 'Je gegevens',
  'account.data.about':
    'Eén JSON-bestand met alles wat de server over je bewaart: account, toegangssleutels (zonder de sleutels zelf), sessies, profielen, favorieten, instellingen, de instelling voor leren, uitkomsten en de regels uit het auditlogboek over je account. Zie de {privacy}.',
  'account.data.privacy': 'privacyverklaring',
  'account.data.export': 'Al mijn gegevens exporteren',
  'account.data.exported': {
    one: 'Geëxporteerd: je account, profielen, instellingen en {count} uitkomst.',
    other: 'Geëxporteerd: je account, profielen, instellingen en {count} uitkomsten.',
  },
  'account.data.notExported': 'Niet geëxporteerd: {reason}',

  'account.delete.title': 'Account verwijderen',
  'account.delete.about':
    'Verwijdert je account en al zijn gegevens meteen van de server: toegangssleutels, sessies, profielen, instellingen en elke uitkomst. Dit kun je niet ongedaan maken. Exporteer eerst als je een kopie wilt.',
  'account.delete.typeUsername': 'Typ ter bevestiging je gebruikersnaam ({username})',
  'account.delete.mismatch': 'Typ ter bevestiging je gebruikersnaam precies zoals hij is.',
  'account.delete.button': 'Mijn account verwijderen',
  'account.delete.notDeleted': 'Niet verwijderd: {reason}',
} as const satisfies Translation<typeof en>;
