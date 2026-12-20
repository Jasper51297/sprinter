/**
 * Which option is which across two answers to the same question. Times move with delays and the
 * server's order can change, so an option is recognised by its trains (trip ids) and the
 * stations where it changes. After a refresh, a screen showing an option (itinerary, transfer
 * detail, live mode) keeps showing the same option at its new place in the merged lists
 * (`domain/pages.ts`).
 */
import type { Itinerary, SearchLookup } from '@sprinter/contracts';
import type { Group } from '../routes.ts';
import type { Merged } from './pages.ts';

/** The trains and change stations of an option, as one string. */
export function optionKey(it: Itinerary, lookup: SearchLookup): string {
  return it.legs
    .map((leg) =>
      leg.kind === 'ride'
        ? `ride:${lookup.trips[leg.tripIdx]?.id ?? '?'}`
        : `change:${lookup.complexes[leg.complexIdx]?.id ?? '?'}`,
    )
    .join('|');
}

/** Where the option with `key` is in `merged`: its own group first, then the other. */
export function findOption(
  merged: Merged,
  key: string,
  group: Group,
): { readonly group: Group; readonly index: number } | null {
  const other: Group = group === 'bet' ? 'base' : 'bet';
  for (const g of [group, other]) {
    const list = g === 'bet' ? merged.bets : merged.official;
    const index = list.findIndex((o) => optionKey(o.it, o.view.lookup) === key);
    if (index >= 0) {
      return { group: g, index };
    }
  }
  return null;
}
