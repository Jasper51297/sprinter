/** Nederlandse teksten: search. Same keys and placeholders as `../en/search.ts`. */
import type { Translation } from '../types.ts';
import type { search as en } from '../en/search.ts';

export const search = {
  'search.title': 'Reis plannen',
  'search.engine.noData':
    'Je Sprinter-server heeft nog geen dienstregeling. De worker maakt er een zodra hij voor het eerst start.',
  'search.engine.loading':
    'Je Sprinter-server laadt de dienstregeling; zoeken kan iets langer duren.',
  'search.engine.warmingUp': 'Je Sprinter-server start zijn routeplanner; zoeken kan langer duren.',
  'search.engine.failed':
    'Je Sprinter-server kon de dienstregeling niet laden. Kijk op de server wat er mis is.',
  'search.chooseBoth': 'Kies beide stations.',
  'search.sameStation': 'Van en naar zijn hetzelfde station.',
  'search.outsideNow':
    'De dienstregeling op je server loopt alleen over {range}. De worker maakt elke nacht een nieuwe: kijk op de server wat er mis is.',
  'search.outsideChosen':
    'De dienstregeling op je server loopt over {range}. Kies een vertrek op een van die dagen.',
  'search.loadingStations': 'Stations laden van je Sprinter-server…',
  'search.mode.label': 'Vertrek of aankomst',
  'search.mode.leave': 'Vertrek',
  'search.mode.arrive': 'Aankomst',
  'search.day': 'Dag',
  'search.location.use': 'Gebruik mijn locatie',
  'search.location.locating': 'Dichtstbijzijnde halte zoeken…',
  'search.location.found': 'Dichtstbijzijnde station: {station}, op {distance}.',
  'search.location.foundStop': 'Dichtstbijzijnde halte: {station}, op {distance}.',
  'search.location.useStation': 'Neem het dichtstbijzijnde treinstation: {station}, op {distance}',
  'search.location.noStation': 'Sprinter kent geen station in de buurt van je locatie.',
  'search.location.denied':
    'Sprinter mag je locatie niet gebruiken. Sta het toe in de instellingen van je browser, of typ een station.',
  'search.location.unavailable': 'Je locatie is nu niet beschikbaar. Typ een station.',
  'search.location.unsupported': 'Deze browser kan je locatie niet geven. Typ een station.',
  'search.location.private':
    'Je locatie blijft op deze telefoon: alleen het station gaat naar je Sprinter-server.',
  'search.distance.m': '{n} m',
  'search.distance.km': '{km} km',
  'search.notCovered': '(geen dienstregeling)',
  'search.timeMissing':
    'Die tijd bestaat niet in Nederland: de klok gaat die nacht een uur vooruit. Kies een andere tijd.',
  'search.from': 'Van',
  'search.to': 'Naar',
  'search.swap': 'Van en naar omwisselen',
  'search.when': 'Wanneer',
  'search.now': 'Nu',
  'search.hour': 'Uur',
  'search.minute': 'Minuut',
  'search.coverage': 'Dienstregeling op je server: {range}.',
  'search.go': 'Zoeken',
  'search.searching': 'Zoeken…',
  'search.slow': 'Zoeken met bussen kan een paar seconden duren.',
  'search.station.placeholder': 'Stationsnaam of -code',
  'search.station.matches': 'Stations voor ‘{field}’',
  'search.station.recent': 'Recente stations',
  'search.station.count': { one: '{count} station gevonden', other: '{count} stations gevonden' },
} as const satisfies Translation<typeof en>;
