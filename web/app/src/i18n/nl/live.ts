/** Nederlandse teksten: live. Same keys and placeholders as `../en/live.ts`. */
import type { Translation } from '../types.ts';
import type { live as en } from '../en/live.ts';

export const live = {
  'live.verdict.go': 'GA',
  'live.verdict.tight': 'KRAP',
  'live.verdict.nogo': 'STOP',
  'live.verdict.stale': 'OUD',

  'live.title': 'Live: overstap in {station}',
  'live.reestimateFailed': 'Nieuw spoor, maar geen nieuwe schatting: {problem}',
  'live.reestimatePending': 'Nieuw spoor, nog geen nieuwe schatting: {problem} {retry}',
  'live.searchAgainFailed': 'Opnieuw zoeken mislukt: {error}',
  'live.searchAgain': 'Opnieuw zoeken',
  'live.searching': 'Zoeken…',
  'live.doorsCloseIn': 'Deuren sluiten over',
  'live.platformChanged': 'Spoor (GEWIJZIGD)',
  'live.platformLive': 'Spoor (live)',
  'live.platformPlanned': 'Spoor (gepland)',
  'live.fallbackTitle': 'Terugvaloptie',
  'live.ifYouMissIt': 'Als je hem mist: {fallback}',
  'live.noFallback': 'Geen terugvaloptie berekend voor deze overstap.',
  'live.nextTrain': 'Volgende trein',
  'live.fallbackAt': '{trains} om {time}',
  'live.fallbackArriving': '{train}, aankomst {arrival}',
  'live.fallbackCost': '{text} ({cost})',
  'live.timeOnTime': '{time} (op tijd)',
  'live.timeDelay': '{time} ({delay})',
  'live.times': 'Aankomst {arrival} · vertrek {departure}',
  'live.slack': 'Speling: {s} s',
  'live.noDataYet': 'Nog geen live-gegevens.',
  'live.dataAge': 'Live-gegevens {age} s oud.',
  'live.screenOn': 'Het scherm blijft aan.',
  'live.screenUnsupported': 'Deze browser kan het scherm niet aan houden.',
  'live.screenMayTurnOff': 'Het scherm kan uitgaan.',
  'live.exit': 'Live-modus verlaten',

  'live.reason.noTrainNumbers':
    'Voor deze ritten zijn geen live-gegevens (tram, metro, bus of geen treinnummer).',
  'live.reason.waiting': 'Wachten op live-gegevens…',
  'live.reason.missingTrain': 'Geen live-gegevens voor trein {train}.',
  'live.reason.stale': 'Live-gegevens zijn {age} s oud (meer dan {limit} s).',
  'live.reason.noStop': 'Trein {train} stopt volgens de gegevens niet in {station}.',
  'live.reason.cancelled': '{train} rijdt niet in {station}.',
  'live.reason.noCall': '{train} stopt niet in {station}.',
  'live.reason.boardingClosed': 'Instappen in de aansluitende trein kan niet meer.',
  'live.reason.leaving': 'De aansluitende trein vertrekt nu.',
  'live.reason.oneSideNoLive':
    'Eén kant heeft geen live-gegevens (tram, metro of bus): geplande tijden gebruikt.',
  'live.reason.platformNoTime': 'Spoor gewijzigd naar {code}; ook daarvoor was er te weinig tijd.',
  'live.reason.platformReestimating':
    'Spoor gewijzigd naar {code}: de looptijd wordt opnieuw geschat…',
  'live.reason.platformNoEstimate':
    'Spoor gewijzigd naar {code}: geen schatting voor de nieuwe looproute.',
  'live.reason.short': 'Te weinig tijd: volgens Sprinter kom je {s} s tekort.',
  'live.reason.platformRedone': 'Spoor gewijzigd naar {code} (opnieuw geschat).',
  'live.reason.onlySpare': 'Volgens Sprinter maar {s} s over.',
  'live.reason.spareNotLive': '{s} s over, maar niet alles is live.',
  'live.reason.spare': 'Volgens Sprinter {s} s over.',
  'live.warning.levelCrossing':
    'Deze looproute steekt het spoor over bij een overweg: de slagbomen kunnen dichtgaan voor de trein die je wilt halen. Kans onbekend.',
  'live.warning.busTimeApproximate':
    'De tijd van de bus bij deze halte is een schatting: hij kan eerder vertrekken. Kans onbekend.',

  'live.poll.signedOut': 'Je bent uitgelogd: log opnieuw in om live-gegevens te krijgen.',
  'live.poll.accountChanged':
    'In een ander tabblad is deze browser met een ander account ingelogd.',
  'live.poll.refused': 'De server weigerde live-gegevens voor deze sessie.',
  'live.poll.rateLimited':
    'Live-gegevens zijn even druk voor je account (je deelt de NS-aanvragen met anderen); je ziet de laatst bekende gegevens en Sprinter vraagt het zo opnieuw.',
  'live.poll.offline': 'Geen verbinding met je Sprinter-server.',
  'live.poll.server': 'De server had een probleem; Sprinter probeert het opnieuw.',
  'live.poll.badResponse': 'De server stuurde iets onverwachts; Sprinter probeert het opnieuw.',

  'live.retryOnline': 'Opnieuw proberen zodra de telefoon weer online is.',
  'live.retryIn': 'Opnieuw proberen over {s} s.',
} as const satisfies Translation<typeof en>;
