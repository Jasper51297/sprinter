/** Nederlandse teksten: settings. Same keys and placeholders as `../en/settings.ts`. */
import type { Translation } from '../types.ts';
import type { settings as en } from '../en/settings.ts';

export const settings = {
  'settings.title': 'Instellingen',

  'settings.account.title': 'Je account',
  'settings.account.notConnected': 'Niet verbonden met je Sprinter-server.',
  'settings.account.signedIn': 'Ingelogd als {username}.',
  'settings.account.signedInAdmin': 'Ingelogd als {username} (beheerder).',
  'settings.account.link': 'Account: toegangssleutels, sessies, exporteren, verwijderen',
  'settings.account.admin': 'Beheer: accounts, links, account aanmaken, auditlog',
  'settings.account.privacy': 'Privacyverklaring',

  'settings.language.title': 'Taal',
  'settings.language.auto': 'Automatisch ({language})',
  'settings.language.nl': 'Nederlands',
  'settings.language.en': 'English',
  'settings.language.notKept':
    'De taal is gewijzigd, maar deze telefoon kon de keuze niet bewaren: hij geldt tot je de app sluit.',

  'settings.modes.title': 'Vervoerswijzen',
  'settings.modes.about':
    'Zoekopdrachten gebruiken alleen de vervoerswijzen die hier aan staan, voor de officiële opties, de gokken en wat je kunt doen als je een overstap mist. De stationslijst toont alleen haltes waar ze stoppen.',
  'settings.modes.lastOne': 'Er blijft altijd minstens één vervoerswijze aan.',
  'settings.modes.notSaved': 'Niet gewijzigd: {reason}',

  'settings.server.title': 'Je Sprinter-server',
  'settings.server.connecting': 'Verbinden…',
  'settings.server.engine': 'Routeplanner',
  'settings.server.timetable': 'Dienstregeling',
  'settings.server.delays': 'Vertragingshistorie',
  'settings.server.maps': 'Stationskaarten',
  'settings.server.live': 'Live-gegevens',
  'settings.engine.ready': 'klaar',
  'settings.engine.noData': 'nog geen dienstregeling',
  'settings.engine.loading': 'dienstregeling wordt geladen',
  'settings.engine.warmingUp': 'wordt gestart',
  'settings.engine.failed': 'de dienstregeling kon niet worden geladen',
  'settings.dataset.none': 'niet op de server',
  'settings.dataset.loaded': 'geladen',
  'settings.dataset.buildUnknown': 'geladen (gemaakt op onbekend tijdstip)',
  'settings.dataset.built': 'gemaakt {at}',
  'settings.dataset.builtAge': 'gemaakt {at} ({age})',

  'settings.learning.title': 'Leren van je uitkomsten',
  'settings.learning.about':
    'Je server leert je tempo en een correctie per sporenpaar uit de uitkomsten die je vastlegt. Hij vertrouwt ze langzaam (de correctie van een paar is na ongeveer 10 uitkomsten halverwege), oudere uitkomsten tellen minder mee (na een jaar voor de helft) en hij blijft binnen grenzen: je snelheid ×0,7–1,4 en hooguit 30 s van een looptijd af. Uitstappen, de poortjes, het fluitsignaal en je reserve worden nooit korter.',
  'settings.learning.loading': 'Laden…',
  'settings.learning.refused': 'Aan. {refused}',
  'settings.learning.off':
    'Uit: zoekopdrachten gebruiken het model zoals het is. Wat er geleerd is, blijft bewaard en staat hieronder.',
  'settings.learning.nothing':
    'Aan. Nog niets geleerd: leg vast hoe je overstappen gingen (Geschiedenis toont ze).',
  'settings.learning.inUse': {
    one: 'Aan: zoekopdrachten gebruiken wat er geleerd is uit {used} van je {count} uitkomst ({effective} na veroudering).',
    other:
      'Aan: zoekopdrachten gebruiken wat er geleerd is uit {used} van je {count} uitkomsten ({effective} na veroudering).',
  },
  'settings.learning.updating': 'Je server leert nog van je laatste wijzigingen.',
  'settings.learning.switch': 'Plan met wat er van mijn uitkomsten geleerd is',
  'settings.learning.on': 'Leren aan: zoekopdrachten gebruiken wat er geleerd is.',
  'settings.learning.offDone': 'Leren uit: zoekopdrachten gebruiken het model zoals het is.',
  'settings.learning.notChanged': 'Niet gewijzigd: {error}',
  'settings.learning.factors': 'Je snelheidsfactoren',
  'settings.learning.factorsNote':
    'De gedeelde factor geldt voor profielen zonder eigen uitkomsten. Correcties per sporenpaar staan in Geschiedenis.',
  'settings.learning.since': 'Leert van uitkomsten die sinds {at} zijn vastgelegd.',
  'settings.learning.resetGroup': 'Leren resetten?',
  'settings.learning.resetConfirm': 'Resetten: alleen van nieuwe uitkomsten leren',
  'settings.learning.resetDone':
    'Leren gereset: alleen uitkomsten die je vanaf nu vastlegt tellen mee. Je uitkomsten blijven bewaard.',
  'settings.learning.reset': 'Leren resetten',

  'settings.app.title': 'App',
  'settings.app.version': 'Versie {version}.',
  'settings.app.install': 'Nieuwe versie installeren (laadt opnieuw)',
  'settings.app.upToDate': 'Bijgewerkt.',
  'settings.app.privacy':
    'Geen analytics en geen servers van derden. Je locatie wordt alleen op deze telefoon gebruikt, als je op ‘Gebruik mijn locatie’ tikt, en wordt nooit verstuurd. Sprinter heeft een verbinding met je server nodig: zonder kan het niet zoeken.',
} as const satisfies Translation<typeof en>;
