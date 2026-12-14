/**
 * The favourites row on the search screen: one tap searches that journey, leaving now. A
 * favourite whose station is not in the server's timetable is shown, but cannot be tapped.
 * Favourites are stored with the account on the server (decision D25); they are edited on the
 * favourites screen (`screens/FavouritesScreen.tsx`).
 */
import type { FavouriteView, StationOption } from '@sprinter/contracts';
import { t } from '../i18n/index.ts';
import { href } from '../routes.ts';

/** 'Schiedam Centrum → Utrecht Centraal' (the ids when a station is unknown). */
export function journeyName(
  stations: readonly StationOption[],
  f: Pick<FavouriteView, 'fromId' | 'toId'>,
): string {
  const name = (id: string): string => stations.find((s) => s.id === id)?.name ?? id;
  return t('favourites.journey', { from: name(f.fromId), to: name(f.toId) });
}

/** What a favourite is called: its own label, else its journey. */
export function favouriteName(stations: readonly StationOption[], f: FavouriteView): string {
  return f.label ?? journeyName(stations, f);
}

export function FavouritesRow(props: {
  readonly favourites: readonly FavouriteView[];
  readonly stations: readonly StationOption[];
  readonly busy: boolean;
  readonly onSearch: (f: FavouriteView) => void;
}) {
  const { favourites, stations } = props;
  if (favourites.length === 0) {
    return null;
  }
  return (
    <section className="favourites" aria-labelledby="favourites-title">
      <div className="favourites-head">
        <h3 id="favourites-title">{t('favourites.title')}</h3>
        <a href={href({ name: 'favourites' })}>{t('favourites.edit')}</a>
      </div>
      <ul className="favourite-list">
        {favourites.map((f) => (
          <li key={`${f.fromId}>${f.toId}`}>
            <button
              type="button"
              className="button subtle favourite"
              disabled={props.busy || !f.available}
              aria-describedby={f.available ? undefined : `fav-${f.fromId}-${f.toId}-gone`}
              onClick={() => props.onSearch(f)}
            >
              <span aria-hidden="true">★ </span>
              {favouriteName(stations, f)}
            </button>
            {!f.available && (
              <span className="sub" id={`fav-${f.fromId}-${f.toId}-gone`}>
                {' '}
                {t('favourites.unavailable')}
              </span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
