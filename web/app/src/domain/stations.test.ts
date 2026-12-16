// @vitest-environment node
// Finding stations by code, name, word starts, accents, "'s-", aliases and small typos.
import { describe, expect, it } from 'vitest';
import {
  editDistance,
  findStations,
  foldWords,
  matchStations,
  type Matchable,
} from './stations.ts';

const S = (code: string, name: string, aliases: string[] = []): Matchable => ({
  id: `stoparea:${code}`,
  code,
  name,
  aliases,
});

/** In the server's order: by name. */
const STATIONS: readonly Matchable[] = [
  S('ht', "'s-Hertogenbosch", ['Den Bosch']),
  S('hto', "'s-Hertogenbosch Oost", ['Den Bosch Oost']),
  S('asd', 'Amsterdam Centraal', ['Amsterdam CS']),
  S('asdz', 'Amsterdam Zuid'),
  S('gvc', 'Den Haag Centraal'),
  S('gv', 'Den Haag HS'),
  S('rtb', 'Rotterdam Blaak'),
  S('rtd', 'Rotterdam Centraal'),
  S('sdm', 'Schiedam Centrum'),
  S('ut', 'Utrecht Centraal'),
  S('uto', 'Utrecht Overvecht'),
  S('utzl', 'Utrecht Zuilen'),
  S('zl', 'Zwolle'),
  S('bkf', 'Bovenkarspel Flora'),
  S('mz', 'Münster (Westf) Hbf'),
];

const names = (query: string, limit?: number): string[] =>
  matchStations(STATIONS, query, limit).map((s) => s.name);

describe('folding names', () => {
  it('drops accents, apostrophes, punctuation and a leading "\'s-"', () => {
    expect(foldWords("'s-Hertogenbosch Oost")).toEqual(['hertogenbosch', 'oost']);
    expect(foldWords('’s Gravenhage')).toEqual(['gravenhage']);
    expect(foldWords('Münster (Westf) Hbf')).toEqual(['munster', 'westf', 'hbf']);
    expect(foldWords('  Utrecht   C. ')).toEqual(['utrecht', 'c']);
    expect(foldWords('s')).toEqual(['s']);
  });
});

describe('edit distance', () => {
  it('counts insertions, deletions, substitutions and swapped neighbours', () => {
    expect(editDistance('schiedm', 'schiedam', 2)).toBe(1);
    expect(editDistance('amstredam', 'amsterdam', 2)).toBe(1);
    expect(editDistance('utrecth', 'utrecht', 2)).toBe(1);
    expect(editDistance('zwolle', 'zwolle', 2)).toBe(0);
    expect(editDistance('abc', 'xyz', 1)).toBe(2);
  });
});

describe('finding stations', () => {
  it('finds a station code first', () => {
    expect(names('asd')[0]).toBe('Amsterdam Centraal');
    expect(names('ut')[0]).toBe('Utrecht Centraal');
    expect(names('RTD')[0]).toBe('Rotterdam Centraal');
  });

  it('ignores "\'s-", apostrophes and accents', () => {
    expect(names("'s-hertogenbosch")).toEqual(["'s-Hertogenbosch", "'s-Hertogenbosch Oost"]);
    expect(names('s hertogenbosch')[0]).toBe("'s-Hertogenbosch");
    expect(names('hertogenbosch')[0]).toBe("'s-Hertogenbosch");
    expect(names('munster')[0]).toBe('Münster (Westf) Hbf');
  });

  it('finds a station by an alias, after the stations matching by name', () => {
    const found = findStations(STATIONS, 'den bosch');
    expect(found[0]?.station.name).toBe("'s-Hertogenbosch");
    expect(found[0]?.alias).toBe('Den Bosch');
    expect(found[1]?.alias).toBe('Den Bosch Oost');
    // "den" also starts Den Haag: a name match comes before an alias match of the same kind.
    expect(names('den')).toEqual([
      'Den Haag Centraal',
      'Den Haag HS',
      "'s-Hertogenbosch",
      "'s-Hertogenbosch Oost",
    ]);
  });

  it('finds a station by the name of a stop area merged into it, and says which', () => {
    // The server sends the names of a complex's merged tram and metro stop areas as other names.
    const rotterdam: readonly Matchable[] = [
      ...STATIONS,
      { id: 'stoparea:stadhuis', code: null, name: 'Stadhuis', aliases: ['Weena'] },
    ];
    const found = findStations(rotterdam, 'weena');
    expect(found.map((m) => [m.station.name, m.alias])).toEqual([['Stadhuis', 'Weena']]);
    expect(findStations(rotterdam, 'stadhuis')[0]?.alias).toBeNull();
  });

  it('allows a small typo, more in a long word', () => {
    expect(names('schiedm')[0]).toBe('Schiedam Centrum');
    expect(names('amstredam')).toEqual(['Amsterdam Centraal', 'Amsterdam Zuid']);
    expect(names('zwole')[0]).toBe('Zwolle');
    expect(names('rotterdma centraal')[0]).toBe('Rotterdam Centraal');
    // No typos in short words: "ux" is not "ut".
    expect(names('ux')).toEqual([]);
  });

  it('ranks the start of the name before words in it, and keeps the server order within', () => {
    expect(names('utrecht c')[0]).toBe('Utrecht Centraal');
    expect(names('utrecht')).toEqual(['Utrecht Centraal', 'Utrecht Overvecht', 'Utrecht Zuilen']);
    expect(names('rotterdam c')).toEqual(['Rotterdam Centraal']);
    expect(names('centraal')).toEqual([
      'Amsterdam Centraal',
      'Den Haag Centraal',
      'Rotterdam Centraal',
      'Utrecht Centraal',
    ]);
    expect(names('centraal utrecht')).toEqual(['Utrecht Centraal']);
    expect(names('denhaag')).toEqual(['Den Haag Centraal', 'Den Haag HS']);
    expect(names('flora')).toEqual(['Bovenkarspel Flora']);
    expect(names('karspel')).toEqual(['Bovenkarspel Flora']);
  });

  it('returns nothing for an empty query and at most the limit', () => {
    expect(names('')).toEqual([]);
    expect(names('  ')).toEqual([]);
    expect(names('a', 2)).toHaveLength(2);
  });
});
