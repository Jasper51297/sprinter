/**
 * The station list the stand-ins answer `/api/station-options` with: the sample's complexes (train
 * stations) and a few more, each with its position (WGS84, 5 decimals), the other names `config/
 * station-aliases.yaml` gives it, whether "nearest station" may pick it, and its modes. One stop
 * area is the RET "Onbekend" kind the server flags (`nearestExcluded`), placed beside Schiedam
 * Centrum so the nearest-station tests show it is skipped; a bus stop lies nearer still, so
 * "Use my location" there finds a bus stop first and offers the train station. Shared by the unit
 * tests and the browser tests.
 */
import type { StationOption } from '@sprinter/contracts';

interface Known {
  readonly lat: number;
  readonly lon: number;
  readonly aliases?: readonly string[];
}

const KNOWN: Readonly<Record<string, Known>> = {
  'Utrecht Centraal': { lat: 52.08944, lon: 5.11028, aliases: ['Utrecht CS'] },
  'Rotterdam Centraal': { lat: 51.925, lon: 4.46889, aliases: ['Rotterdam CS'] },
  'Schiedam Centrum': { lat: 51.92147, lon: 4.40939 },
  'Den Haag Centraal': { lat: 52.08028, lon: 4.325, aliases: ['Den Haag CS'] },
  'Delft Campus': { lat: 51.98958, lon: 4.37708 },
};

/** Stations beyond the sample's complexes. */
const EXTRA: readonly StationOption[] = [
  {
    id: 'stoparea:asd',
    name: 'Amsterdam Centraal',
    code: 'asd',
    aliases: ['Amsterdam CS', "A'dam CS", "'Dam"],
    lat: 52.37889,
    lon: 4.90056,
    nearestExcluded: false,
    modes: ['metro', 'rail', 'tram'],
  },
  {
    id: 'stoparea:rtb',
    name: 'Rotterdam Blaak',
    code: 'rtb',
    aliases: [],
    lat: 51.92,
    lon: 4.48889,
    nearestExcluded: false,
    modes: ['metro', 'rail'],
  },
  {
    id: 'stoparea:ht',
    name: "'s-Hertogenbosch",
    code: 'ht',
    aliases: ['Den Bosch'],
    lat: 51.69056,
    lon: 5.29361,
    nearestExcluded: false,
    modes: ['bus', 'rail'],
  },
  {
    id: 'stoparea:ret-onbekend',
    name: 'Onbekend',
    code: null,
    aliases: [],
    lat: 51.9215,
    lon: 4.4094,
    nearestExcluded: true,
    modes: ['metro'],
  },
  {
    id: 'stoparea:3014120',
    name: 'Schiedam, Broersvest',
    code: null,
    aliases: [],
    lat: 51.92152,
    lon: 4.4089,
    nearestExcluded: false,
    modes: ['bus'],
  },
  {
    id: 'stoparea:3013911',
    name: 'Utrecht, Neude',
    code: null,
    aliases: [],
    lat: 52.09275,
    lon: 5.11991,
    nearestExcluded: false,
    modes: ['bus'],
  },
  {
    id: 'stoparea:3051002',
    name: 'Amsterdam, Leidseplein',
    code: null,
    aliases: [],
    lat: 52.36385,
    lon: 4.88309,
    nearestExcluded: false,
    modes: ['bus', 'tram'],
  },
];

/** The station options for these complexes plus the extra stations, sorted by name. */
export function stationOptions(
  complexes: readonly {
    readonly id: string;
    readonly name: string;
    readonly iffCode: string | null;
  }[],
): StationOption[] {
  return [
    ...complexes.map((c): StationOption => {
      const known = KNOWN[c.name];
      return {
        id: c.id,
        name: c.name,
        code: c.iffCode,
        aliases: [...(known?.aliases ?? [])],
        lat: known?.lat ?? null,
        lon: known?.lon ?? null,
        nearestExcluded: known === undefined,
        modes: ['rail'],
      };
    }),
    ...EXTRA,
  ].sort((a, b) => a.name.localeCompare(b.name, 'nl'));
}
