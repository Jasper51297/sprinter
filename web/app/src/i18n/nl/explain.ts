/** Nederlandse teksten: explain. Same keys and placeholders as `../en/explain.ts`. */
import type { Translation } from '../types.ts';
import type { explain as en } from '../en/explain.ts';

export const explain = {
  'explain.level.seriesStationBucket': 'deze treinserie op dit station {when}',
  'explain.level.stationBucket': 'dit station {when}',
  'explain.when.weekdayPeak': 'op werkdagen in de spits',
  'explain.when.weekdayOffpeak': 'op werkdagen buiten de spits',
  'explain.when.weekend': 'in het weekend',
  'explain.when.unknown': 'op dit moment van de dag',
  'explain.level.station': 'dit station',
  'explain.level.global': 'alle stations',
  'explain.lineLevel.lineStopBucket': 'deze lijn bij deze halte {when}',
  'explain.lineLevel.lineStop': 'deze lijn bij deze halte',
  'explain.lineLevel.lineBucket': 'deze lijn {when}',
  'explain.lineLevel.line': 'alle haltes van deze lijn',
  'explain.geometry.osm': 'stationskaart van OpenStreetMap',
  'explain.geometry.osmManual': 'stationskaart van OpenStreetMap, met de hand gecontroleerd',
  'explain.geometry.heuristic': 'geschatte indeling van het station',

  'explain.driver.inboundDelayHistory': {
    one: 'aankomstvertraging van je trein (historie: {level}, {count} aankomst)',
    other: 'aankomstvertraging van je trein (historie: {level}, {count} aankomsten)',
  },
  'explain.driver.inboundDelayLineHistory': {
    one: 'aankomstvertraging (historie van {level}: {count} vastgelegde aankomst in een periode van 8 weken)',
    other:
      'aankomstvertraging (historie van {level}: {count} vastgelegde aankomsten in een periode van 8 weken)',
  },
  'explain.driver.inboundDelayRealtime':
    'het voertuig waarmee je aankomt heeft {delay} vertraging (live-gegevens)',
  'explain.driver.modelUncertainty': 'overstaptijd ± {sigma} ({geometry})',
  'explain.driver.heuristicNoOutcomes':
    'geschatte indeling van het station en nog geen vastgelegde uitkomsten voor deze twee sporen',
  'explain.driver.heuristicFewOutcomes':
    'geschatte indeling van het station en minder dan één vastgelegde uitkomst voor deze twee sporen, als oudere uitkomsten minder meetellen',
  'explain.driver.noDelayModel': 'geen vertragingsmodel geladen',
  'explain.driver.noDelayMetro': 'nog geen vertragingshistorie voor de metro',
  'explain.driver.noDelayTram': 'nog geen vertragingshistorie voor de tram',
  'explain.driver.noDelayBus': 'nog geen vertragingshistorie voor de bus',
  'explain.driver.noDelayOtherMode':
    'nog geen vertragingshistorie voor deze vervoerssoort ({mode})',
  'explain.driver.noDelayEntry':
    'geen bruikbare vertragingshistorie voor deze trein op dit station',
  'explain.driver.platformNotConfirmed': 'sporen nog niet bevestigd door live-gegevens',
  'explain.driver.platformChangeLikely':
    '{percent}% van de treinen komt hier op een ander spoor aan dan gepland',
  'explain.driver.liftRequired':
    'de enige route gaat met een lift; wachten op de lift is niet meegerekend',
  'explain.driver.officialChangeNotAllowed':
    'volgens de regels van NS mag deze overstap niet (overstapregel type 3)',
  'explain.driver.onwardMayWait':
    'officiële aansluiting: de trein waar je naar overstapt wacht mogelijk',
  'explain.driver.realtimeStale': 'live-gegevens zijn {age} oud',
  'explain.driver.officialOnlyDesignated':
    'toegestaan als door NS aangewezen aansluiting, maar je profiel heeft {needed} nodig en er is {available}',
  'explain.driver.officialOnlyDesignatedNoPath':
    'toegestaan als door NS aangewezen aansluiting; je profiel heeft hier geen looproute',
  'explain.driver.officialOnlyChangeTime':
    'haalt de overstaptijd van NS ({official}), maar je profiel heeft {needed} nodig en er is {available}',
  'explain.driver.officialOnlyChangeTimeNoPath':
    'haalt de overstaptijd van NS ({official}); je profiel heeft hier geen looproute',
  'explain.driver.positionUnvalidated':
    'de positie van de trein {source} is nog niet getoetst aan waar treinen stoppen, dus de kans wordt niet geschat',
  'explain.driver.busTimeApproximate':
    'de tijd van de bus bij deze halte is een schatting: hij kan eerder vertrekken, dus de kans wordt niet geschat',
  'explain.driver.levelCrossing':
    'deze looproute steekt het spoor over bij een overweg: de slagbomen kunnen dichtgaan voor de trein die je wilt halen',
  'explain.driver.estimateShort': 'je schatting heeft {short} meer nodig dan de beschikbare tijd',
  'explain.driver.boardsAfterWhistle':
    'instappen {into} binnen de laatste {lead} voor vertrek: de vervoerder staat dat niet toe en de deuren kunnen al sluiten',

  'explain.assumption.bestDoor':
    'gaat ervan uit dat je bij de beste deur staat (waar de trein langs het perron stopt, is onbekend)',
  'explain.assumption.coach':
    'gaat ervan uit dat je in rijtuig {coach} van {coaches} zit, geteld vanaf de voorkant{unit}, en uitstapt bij de deur die het dichtst bij je route is; {source}',
  'explain.assumption.onwardDoor':
    'gaat ervan uit dat je de volgende trein instapt bij de deur die het dichtst bij je route is{unit}; {source}',
  'explain.coach.unit': ' (treinstel {unit} van {units})',
  'explain.coach.onwardUnit':
    ' van treinstel {unit} van {units}, dat je volgende overstap nodig heeft',
  'explain.coach.onwardCoach': ' van rijtuig {coach}, dat je volgende overstap nodig heeft',
  'explain.coach.sourceNs': 'de positie van de trein komt van NS',
  'explain.coach.fromNs': 'van NS',
  'explain.coach.fromStopBoards': 'uit de stopborden (OpenStreetMap)',
  'explain.coach.sourceStopBoards':
    'de positie van de trein is geschat uit de stopborden (OpenStreetMap)',
  'explain.assumption.heuristicGeometry':
    'geschatte indeling van het station: geen stationskaart voor deze twee sporen',
  'explain.assumption.lift': 'gaat met een lift: er is geen route met trappen of roltrappen',
  'explain.assumption.gates':
    'inclusief {seconds} om uit en in te checken bij de poortjes of incheckpalen (een overstap tussen trein, metro, tram of bus)',
  'explain.assumption.learnedSpeed':
    'inclusief een correctie die is geleerd van je vastgelegde uitkomsten: snelheid ×{factor} (uit {outcomes})',
  'explain.assumption.learnedSpeedAndPair':
    'inclusief een correctie die is geleerd van je vastgelegde uitkomsten: snelheid ×{factor} (uit {outcomes}); deze twee sporen {when} {correction} (uit {pairOutcomes})',
  'explain.assumption.calibrationWait':
    'inclusief {wait} wachten tot {time}: vanaf dan loop je hier volgens je vastgelegde uitkomsten sneller (meegeteld in de correctie)',
  'explain.assumption.officialDesignated':
    'officiële, door NS aangewezen aansluiting: toegestaan zolang de trein waar je naar overstapt niet is vertrokken (overstapregel type 0)',
  'explain.assumption.officialTimed':
    'officiële aansluiting: de trein waar je naar overstapt wacht mogelijk (overstapregel type 1)',
  'explain.assumption.officialMinimum':
    'officiële minimale overstaptijd: {seconds} (overstapregel type 2)',
  'explain.assumption.officialStationTime':
    'officiële overstaptijd zoals NS die rekent: {seconds} (standaardoverstaptijd van NS in {station})',
  'explain.assumption.officialDefaultForMode':
    'officiële overstaptijd zoals NS die rekent: {seconds} (standaard voor de {mode} zonder officiële stationstijd)',
  'explain.assumption.officialDefaultBetweenModes':
    'officiële overstaptijd zoals NS die rekent: {seconds} (overstap tussen {fromMode} en {toMode})',
  'explain.assumption.officialRelaxedFloor':
    'geen officiële overstaptijd hier: {seconds} is de loopschatting van Sprinter voor iemand die rustig loopt, geen tijd van NS (langer dan de standaard van {default})',
} as const satisfies Translation<typeof en>;
