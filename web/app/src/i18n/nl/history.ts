/** Nederlandse teksten: history. Same keys and placeholders as `../en/history.ts`. */
import type { Translation } from '../types.ts';
import type { history as en } from '../en/history.ts';

export const history = {
  'history.outcome.room': 'Ruim gehaald',
  'history.outcome.just': 'Net gehaald',
  'history.outcome.missed': 'Gemist',
  'history.log.button': 'Uitkomst vastleggen',
  'history.log.group': 'Hoe ging de overstap?',
  'history.log.cannot': 'Deze overstap kon niet worden vastgelegd.',
  'history.log.notLogged': 'Niet vastgelegd: {error}',
  'history.log.logged': 'Vastgelegd: {outcome}.',
  'history.log.wholeSeconds': 'Vul hele seconden in, tot {max}.',
  'history.log.secondsNotSaved': 'Seconden niet opgeslagen: {error}',
  'history.log.secondsCleared': 'Seconden gewist.',
  'history.log.secondsSaved': 'Opgeslagen: {s} s.',
  'history.log.notRemoved': 'Niet verwijderd: {error}',
  'history.log.removed': 'Uitkomst verwijderd.',
  'history.log.missedBy': 'Met hoeveel seconden gemist? (niet verplicht)',
  'history.log.spare': 'Hoeveel seconden over? (niet verplicht)',
  'history.log.saveSeconds': 'Seconden opslaan',
  'history.log.undo': 'Ongedaan maken',
  'history.gone': 'Deze uitkomst staat niet meer op je Sprinter-server.',

  'history.bucket.weekdayPeak': 'de spits op werkdagen',
  'history.bucket.weekdayOffpeak': 'de daluren op werkdagen',
  'history.bucket.weekend': 'het weekend',
  'history.outcomes': { one: '{count} uitkomst', other: '{count} uitkomsten' },
  'history.speed.asModel': '×{factor} (gelijk aan het model)',
  'history.speed.faster': '×{factor} ({percent} % sneller dan het model)',
  'history.speed.slower': '×{factor} ({percent} % langzamer dan het model)',
  'history.speed.line': '{who}: {speed}, uit {outcomes}',
  'history.speed.shared': 'Gedeelde factor',
  'history.versus.none': 'geen seconden genoteerd, dus geen vergelijking met het model',
  'history.versus.faster':
    '{s} s sneller dan het model (mediaan van {timed} met genoteerde seconden)',
  'history.versus.slower':
    '{s} s langzamer dan het model (mediaan van {timed} met genoteerde seconden)',
  'history.versus.even':
    'ongeveer even snel als het model (mediaan van {timed} met genoteerde seconden)',
  'history.tally': {
    one: '{count} uitkomst: {room} ruim gehaald, {just} net gehaald, {missed} gemist',
    other: '{count} uitkomsten: {room} ruim gehaald, {just} net gehaald, {missed} gemist',
  },
  'history.correction': '{signed} s in {bucket} (uit {outcomes})',
  'history.platform.code': 'spoor {code}',
  'history.platform.metro': 'metroperron',
  'history.platform.tram': 'tramhalte',
  'history.platform.tramCode': 'perron {code}',
  'history.platform.bus': 'bushalte',
  'history.platform.busCode': 'halte {code}',
  'history.platform.unknown': 'spoor ?',
  'history.platform.gone': 'spoor ? ({id})',
  'history.learned.none': 'niets voor deze overstap',
  'history.learned.note': 'geleerd van je uitkomsten: {parts}',
  'history.learned.speed': 'snelheid ×{factor} uit {outcomes}',
  'history.learned.pair': 'dit sporenpaar {signed} s uit {outcomes}',
  'history.leftOut.beforeReset': {
    one: 'Niet gebruikt om te leren: {count} uitkomst die vóór het resetten is vastgelegd.',
    other: 'Niet gebruikt om te leren: {count} uitkomsten die vóór het resetten zijn vastgelegd.',
  },
  'history.leftOut.noProfileEstimate': {
    one: 'Niet gebruikt om te leren: {count} uitkomst die zonder de schatting van je profiel is vastgelegd.',
    other:
      'Niet gebruikt om te leren: {count} uitkomsten die zonder de schatting van je profiel zijn vastgelegd.',
  },
  'history.leftOut.noEstimateForNewPlatform': {
    one: 'Niet gebruikt om te leren: {count} uitkomst waarbij de trein naar een ander spoor ging en er geen schatting voor het nieuwe spoor is vastgelegd.',
    other:
      'Niet gebruikt om te leren: {count} uitkomsten waarbij de trein naar een ander spoor ging en er geen schatting voor het nieuwe spoor is vastgelegd.',
  },
  'history.leftOut.platformUnknown': {
    one: 'Niet gebruikt om te leren: {count} uitkomst waarbij de live-gegevens een spoor noemden dat de huidige dienstregeling niet kent.',
    other:
      'Niet gebruikt om te leren: {count} uitkomsten waarbij de live-gegevens een spoor noemden dat de huidige dienstregeling niet kent.',
  },
  'history.leftOut.implausible': {
    one: 'Niet gebruikt om te leren: {count} uitkomst die zou neerkomen op een looptijd van minder dan 0 s of meer dan 10 minuten.',
    other:
      'Niet gebruikt om te leren: {count} uitkomsten die zouden neerkomen op een looptijd van minder dan 0 s of meer dan 10 minuten.',
  },
  'history.refused':
    'Wat er geleerd is, kwam niet door de controles. Zoekopdrachten gebruiken daarom het model zoals het is.',
  'history.pending.updates': '{pending} Dit werkt zichzelf bij.',
  'history.pending.lookAgain': '{pending} Kijk over een minuut nog eens.',

  'history.title': 'Geschiedenis',
  'history.intro': 'Je vastgelegde overstappen, bewaard op je Sprinter-server.',
  'history.loading': 'Laden…',
  'history.learning.off':
    'Leren staat uit (Instellingen): zoekopdrachten gebruiken het model zoals het is.',
  'history.learning.nothing': 'Nog niets geleerd: zoekopdrachten gebruiken het model zoals het is.',
  'history.learning.inUse': 'Zoekopdrachten gebruiken wat je server leerde uit {outcomes}.',
  'history.beat.title': 'Waar je sneller bent dan het model',
  'history.beat.error': 'Het overzicht kon niet worden geladen: {error}',
  'history.beat.intro':
    'Je tijd te voet (van uitstappen tot de deuren) tegenover die van het model, uit de uitkomsten waarbij je seconden noteerde.',
  'history.beat.updating': 'Je server leert nog van je laatste wijzigingen.',
  'history.beat.none': 'Nog geen uitkomsten.',
  'history.beat.correction': 'Geleerde correctie: {value}',
  'history.beat.noneYet': 'nog geen',
  'history.list.title': 'Je uitkomsten',
  'history.list.empty': 'Nog niets vastgelegd. Gebruik na een overstap “Uitkomst vastleggen”.',
  'history.list.spare': '({s} s)',
  'history.list.slack': 'verwachte speling {s} s',
  'history.list.newest': {
    one: 'Je ziet je nieuwste {count} uitkomst.',
    other: 'Je ziet je nieuwste {count} uitkomsten.',
  },
  'history.list.older': 'Oudere uitkomsten tonen',
  'history.list.olderFailed': 'Oudere uitkomsten niet geladen: {error}',
  'history.export': 'JSON exporteren',
  'history.import': 'JSON importeren',
  'history.exported': {
    one: '{count} uitkomst geëxporteerd.',
    other: '{count} uitkomsten geëxporteerd.',
  },
  'history.notExported': 'Niet geëxporteerd: {error}',
  'history.imported': {
    one: '{count} uitkomst geïmporteerd.',
    other: '{count} uitkomsten geïmporteerd.',
  },
  'history.importSkipped': {
    one: '{count} stond al op je server.',
    other: '{count} stonden al op je server.',
  },
  'history.notImported': 'Niet geïmporteerd: {error}',
  'history.importTooLarge':
    'Niet geïmporteerd: het bestand is groter dan {mib} MiB, het maximum dat je server aanneemt.',
  'history.importNotJson': 'Niet geïmporteerd: het bestand is geen JSON.',

  'history.legacy.group': 'Uitkomsten op deze telefoon',
  'history.legacy.offer': {
    one: 'Op deze telefoon staat {count} uitkomst die een eerdere versie van Sprinter heeft vastgelegd, van vóór de accounts. Die kan van iemand anders zijn. Er wordt niets verstuurd tenzij je daarvoor kiest.',
    other:
      'Op deze telefoon staan {count} uitkomsten die een eerdere versie van Sprinter heeft vastgelegd, van vóór de accounts. Die kunnen van iemand anders zijn. Er wordt niets verstuurd tenzij je daarvoor kiest.',
  },
  'history.legacy.add': 'Voeg ze toe aan {name}',
  'history.legacy.thisAccount': 'dit account',
  'history.legacy.moved': {
    one: '{count} uitkomst die een eerdere versie van Sprinter op deze telefoon vastlegde, staat nu op je server.',
    other:
      '{count} uitkomsten die een eerdere versie van Sprinter op deze telefoon vastlegde, staan nu op je server.',
  },
  'history.legacy.notUploaded':
    'Uitkomsten die een eerdere versie van Sprinter op deze telefoon vastlegde, zijn nog niet geüpload: {problem} Sprinter probeert het opnieuw zodra je server weer bereikbaar is.',
  'history.legacy.notAllUploaded':
    'Uitkomsten die een eerdere versie van Sprinter op deze telefoon vastlegde, zijn nog niet allemaal geüpload: {problem} Sprinter probeert het opnieuw zodra je server weer bereikbaar is.',
  'history.legacy.readFailed': 'Sprinter kon de uitkomsten op deze telefoon niet lezen.',
  'history.legacy.kept': {
    one: '{count} uitkomst die een eerdere versie van Sprinter op deze telefoon vastlegde, kan niet worden geüpload: je server accepteert de vorm niet (bijvoorbeeld uitkomsten met demogegevens). Die blijft op deze telefoon tot je die verwijdert.',
    other:
      '{count} uitkomsten die een eerdere versie van Sprinter op deze telefoon vastlegde, kunnen niet worden geüpload: je server accepteert de vorm niet (bijvoorbeeld uitkomsten met demogegevens). Ze blijven op deze telefoon tot je ze verwijdert.',
  },
  'history.legacy.download': 'Download ze',
  'history.legacy.delete': 'Verwijder ze van deze telefoon',
} as const satisfies Translation<typeof en>;
