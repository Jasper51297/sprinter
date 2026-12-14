/**
 * Which option is which across two answers to the same question. Times move with delays and the
 * server's order can change, so an option is recognised by its trains (trip ids) and the
 * stations where it changes. After a refresh, a screen showing an option (itinerary, transfer
 * detail, live mode) keeps showing the same option at its new place in the list.
 */
import type { Itinerary, SearchLookup, SearchView } from '@sprinter/contracts';
import type { Group } from '../routes.ts';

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

function list(view: SearchView, group: Group): readonly Itinerary[] {
  return group === 'bet' ? view.result.aggressive : view.result.baseline;
}

/** The option at `group`/`index` of `view`; null when there is none. */
export function optionAt(view: SearchView, group: Group, index: number): Itinerary | null {
  return list(view, group)[index] ?? null;
}

/** Where the option with `key` is in `view`: its own group first, then the other. */
export function findOption(
  view: SearchView,
  key: string,
  group: Group,
): { readonly group: Group; readonly index: number } | null {
  const other: Group = group === 'bet' ? 'base' : 'bet';
  for (const g of [group, other]) {
    const index = list(view, g).findIndex((it) => optionKey(it, view.lookup) === key);
    if (index >= 0) {
      return { group: g, index };
    }
  }
  return null;
}
