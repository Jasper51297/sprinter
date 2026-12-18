/**
 * Finding a station or stop by what you type: part of its name, its station code ("asd", "ut"),
 * another name it is known by (an alias the server sends: "Den Bosch", or the name of a metro,
 * tram or bus stop merged into the station, "Weena" for Stadhuis), with small typos.
 *
 * Names and queries are compared in a folded form: accents removed ("ü" → "u"), apostrophes
 * removed, every other character that is not a letter or digit a space, lower case, and a
 * leading "'s-" dropped ("'s-Hertogenbosch" → "hertogenbosch").
 *
 * The best matches come first, in tiers:
 *
 * 0. the station code, exactly;
 * 1. the whole name;
 * 2. the start of the name ("utrecht c" → Utrecht Centraal);
 * 3. the start of words of the name, in order ("rotterdam c");
 * 4. the start of words of the name, in any order ("centraal utrecht");
 * 5. the name without its spaces starts with the query without spaces ("denhaag");
 * 6. every word matches the start of a word of the name with at most one typo, or two for words
 *    of 8 letters or more ("schiedm" → Schiedam Centrum); only for words of 4 letters or more;
 * 7. the query (3 letters or more) appears anywhere in the name.
 *
 * A match on an alias counts half a tier less than the same match on the name. Within a tier,
 * train stations (`modes` holds rail) come before other stops, and otherwise the stations keep
 * the server's order (by name).
 *
 * The folded words of each station are worked out once and kept for as long as the station
 * object lives, so typing into a list of some 20,000 stops folds only the query.
 */

/** What matching needs of a station: its name, code, other names and modes. */
export interface Matchable {
  readonly id: string;
  readonly name: string;
  readonly code: string | null;
  readonly aliases?: readonly string[] | null | undefined;
  readonly modes?: readonly string[] | null | undefined;
}

/** The words of a name or query in folded form. */
export function foldWords(text: string): string[] {
  const words = text
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/['‘’`´]/g, '')
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim()
    .split(' ')
    .filter((w) => w !== '');
  // "'s-Hertogenbosch", "'s Gravenhage": the article is not part of what people type.
  return words.length > 1 && words[0] === 's' ? words.slice(1) : words;
}

/**
 * Optimal string alignment distance (insertions, deletions, substitutions and swaps of two
 * neighbouring letters each count 1), or `limit + 1` once it is certain to exceed `limit`.
 */
export function editDistance(a: string, b: string, limit: number): number {
  if (Math.abs(a.length - b.length) > limit) {
    return limit + 1;
  }
  let prev2: number[] = [];
  let prev: number[] = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const row: number[] = [i];
    let best = i;
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      let d = Math.min((prev[j] ?? 0) + 1, (row[j - 1] ?? 0) + 1, (prev[j - 1] ?? 0) + cost);
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
        d = Math.min(d, (prev2[j - 2] ?? 0) + 1);
      }
      row.push(d);
      best = Math.min(best, d);
    }
    if (best > limit) {
      return limit + 1;
    }
    prev2 = prev;
    prev = row;
  }
  return prev[b.length] ?? limit + 1;
}

/** Typos allowed in a query word: none under 4 letters, 1, or 2 from 8 letters. */
function typosAllowed(word: string): number {
  if (word.length < 4) {
    return 0;
  }
  return word.length >= 8 ? 2 : 1;
}

/** True when `q` is the start of `w`, or close to it (or to `w` itself) within the allowed typos. */
function nearPrefix(q: string, w: string): boolean {
  const limit = typosAllowed(q);
  if (limit === 0) {
    return false;
  }
  return (
    editDistance(q, w.slice(0, q.length), limit) <= limit || editDistance(q, w, limit) <= limit
  );
}

/** Assigns each query word to a different name word, in order when `ordered`. */
function wordsMatch(
  query: readonly string[],
  name: readonly string[],
  ordered: boolean,
  fits: (q: string, w: string) => boolean,
): boolean {
  const used = new Set<number>();
  let from = 0;
  for (const q of query) {
    let found = -1;
    for (let i = ordered ? from : 0; i < name.length; i++) {
      if (!used.has(i) && fits(q, name[i] ?? '')) {
        found = i;
        break;
      }
    }
    if (found < 0) {
      return false;
    }
    used.add(found);
    from = found + 1;
  }
  return true;
}

const prefix = (q: string, w: string): boolean => w.startsWith(q);

/** Folded words, with the words joined by spaces and without them. */
interface Words {
  readonly words: readonly string[];
  readonly spaced: string;
  readonly compact: string;
}

function wordsOf(words: readonly string[]): Words {
  return { words, spaced: words.join(' '), compact: words.join('') };
}

/** The tier of a match of the query against one name (see the module comment); null: none. */
function nameTier(query: Words, name: Words): number | null {
  const q = query.spaced;
  const n = name.spaced;
  if (n === q) {
    return 1;
  }
  if (n.startsWith(q)) {
    return 2;
  }
  if (wordsMatch(query.words, name.words, true, prefix)) {
    return 3;
  }
  if (wordsMatch(query.words, name.words, false, prefix)) {
    return 4;
  }
  if (name.compact.startsWith(query.compact)) {
    return 5;
  }
  if (wordsMatch(query.words, name.words, false, (a, b) => prefix(a, b) || nearPrefix(a, b))) {
    return 6;
  }
  if (q.length >= 3 && n.includes(q)) {
    return 7;
  }
  return null;
}

/** A station's name, code and other names in folded form. */
interface Folded {
  readonly name: Words;
  readonly code: string;
  readonly aliases: readonly (readonly [alias: string, words: Words])[];
}

const FOLDED = new WeakMap<Matchable, Folded>();

function folded(station: Matchable): Folded {
  let f = FOLDED.get(station);
  if (f === undefined) {
    f = {
      name: wordsOf(foldWords(station.name)),
      code: station.code === null ? '' : foldWords(station.code).join(''),
      aliases: (station.aliases ?? []).map((alias) => [alias, wordsOf(foldWords(alias))] as const),
    };
    FOLDED.set(station, f);
  }
  return f;
}

/** True for a train station: its modes hold rail. */
export function isTrainStation(station: Matchable): boolean {
  return station.modes?.includes('rail') === true;
}

/** A station that matched, with the alias it matched on (null: its own name or code). */
export interface StationMatch<S extends Matchable> {
  readonly station: S;
  readonly alias: string | null;
}

/** The stations matching `query`, best first, at most `limit`. */
export function findStations<S extends Matchable>(
  stations: readonly S[],
  query: string,
  limit = 8,
): StationMatch<S>[] {
  const words = foldWords(query);
  if (words.length === 0) {
    return [];
  }
  const q = wordsOf(words);
  const scored: { match: StationMatch<S>; tier: number; rank: number; order: number }[] = [];
  stations.forEach((station, order) => {
    let best: { tier: number; alias: string | null } | null = null;
    const f = folded(station);
    if (words.length === 1 && f.code !== '' && words[0] === f.code) {
      best = { tier: 0, alias: null };
    }
    const own = nameTier(q, f.name);
    if (own !== null && (best === null || own < best.tier)) {
      best = { tier: own, alias: null };
    }
    for (const [alias, aliasWords] of f.aliases) {
      const tier = nameTier(q, aliasWords);
      if (tier !== null && (best === null || tier + 0.5 < best.tier)) {
        best = { tier: tier + 0.5, alias };
      }
    }
    if (best !== null) {
      const rank = isTrainStation(station) ? 0 : 1;
      scored.push({ match: { station, alias: best.alias }, tier: best.tier, rank, order });
    }
  });
  return scored
    .sort((a, b) => a.tier - b.tier || a.rank - b.rank || a.order - b.order)
    .slice(0, limit)
    .map((s) => s.match);
}

/** The stations matching `query`, best first, at most `limit`. */
export function matchStations<S extends Matchable>(
  stations: readonly S[],
  query: string,
  limit = 8,
): S[] {
  return findStations(stations, query, limit).map((m) => m.station);
}
