/**
 * Screen 1: your favourite journeys (one tap searches, leaving now), from / to (with a swap
 * button, your recent stations and "Use my location"), leaving at or arriving by a time ("Now",
 * the default when leaving, or a day and a time in 5-minute steps), and the profile. The
 * stations and the days the timetable covers come from your Sprinter server.
 *
 * "Use my location" works out the nearest stop on the phone (`domain/location.ts`) and offers
 * the nearest train station when that is another one; the position never leaves the phone, only
 * the station chosen goes into the search. A search that runs for a while says that searching
 * with buses can take a few seconds.
 *
 * The station fields, the recent stations and "Use my location" offer only stations a mode
 * chosen in Settings serves (decision D34; `searchableStations`); a favourite or the last
 * search's station is shown as it is.
 */
import {
  FAVOURITE_LIMITS,
  type FavouriteView,
  type StationOption,
  type StatusView,
} from '@sprinter/contracts';
import { useState, type FormEvent } from 'react';
import { FavouritesRow } from '../components/Favourites.tsx';
import { ProfileChips } from '../components/ProfileChips.tsx';
import { SlowSearchNote } from '../components/SlowSearchNote.tsx';
import { StationPicker, type StationNote } from '../components/StationPicker.tsx';
import { TimePicker, type TimeMode, type When } from '../components/TimePicker.tsx';
import { failureText } from '../engine/http.ts';
import { isCovered, timetableCoverage } from '../domain/coverage.ts';
import {
  defaultPick,
  existingPick,
  pickEpoch,
  pickerDays,
  type PickedTime,
} from '../domain/departure.ts';
import {
  canLocate,
  formatDistance,
  locate,
  LocationFailure,
  nearestStops,
  type Nearby,
} from '../domain/location.ts';
import { isTrainStation } from '../domain/stations.ts';

import { t } from '../i18n/index.ts';
import { navigate } from '../routes.ts';
import { useApp, type SearchTime } from '../state.tsx';

/** What the server's routing engine is doing, when it is not ready to search right away. */
const ENGINE_STATE_TEXT = {
  ready: null,
  'no-data': 'search.engine.noData',
  loading: 'search.engine.loading',
  'warming-up': 'search.engine.warmingUp',
  failed: 'search.engine.failed',
} as const satisfies Readonly<Record<StatusView['engineState'], string | null>>;

/**
 * What "Use my location" says under a field, written when drawn: what it found, and the nearest
 * train station when that is another one (`alternative`).
 */
type LocationNote =
  | { readonly kind: 'locating' }
  | {
      readonly kind: 'found';
      readonly station: StationOption;
      readonly distanceM: number;
      readonly alternative: Nearby | null;
    }
  | { readonly kind: 'none' }
  | { readonly kind: 'problem'; readonly problem: LocationFailure['problem'] };

type Field = 'from' | 'to';

function noteText(note: LocationNote, choose: (found: Nearby) => void): StationNote {
  switch (note.kind) {
    case 'locating':
      return { text: t('search.location.locating'), problem: false };
    case 'found': {
      const { alternative } = note;
      const found = { station: note.station.name, distance: formatDistance(note.distanceM) };
      return {
        text: isTrainStation(note.station)
          ? t('search.location.found', found)
          : t('search.location.foundStop', found),
        problem: false,
        ...(alternative === null
          ? {}
          : {
              action: {
                label: t('search.location.useStation', {
                  station: alternative.station.name,
                  distance: formatDistance(alternative.distanceM),
                }),
                onClick: () => choose(alternative),
              },
            }),
      };
    }
    case 'none':
      return { text: t('search.location.noStation'), problem: true };
    case 'problem':
      return {
        text:
          note.problem === 'denied'
            ? t('search.location.denied')
            : note.problem === 'unsupported'
              ? t('search.location.unsupported')
              : t('search.location.unavailable'),
        problem: true,
      };
  }
}

export function SearchScreen() {
  const app = useApp();
  const { status, stations, error: serverError, loading } = app.server;
  const byId = (id: string | undefined): StationOption | null =>
    stations.find((s) => s.id === id) ?? null;
  const [from, setFrom] = useState<StationOption | null>(() => byId(app.search?.query.from));
  const [to, setTo] = useState<StationOption | null>(() => byId(app.search?.query.to));
  const [mode, setMode] = useState<TimeMode>('leave');
  const [when, setWhen] = useState<When>({ kind: 'now' });
  const [pick, setPick] = useState<PickedTime>(() => defaultPick(app.now()));
  /** The hour or minute was chosen; until then a day chip starts from the next 5-minute mark
   * at the moment it is tapped (the screen may have been open a while). */
  const [pickChosen, setPickChosen] = useState(false);
  const [notes, setNotes] = useState<Readonly<Record<Field, LocationNote | null>>>({
    from: null,
    to: null,
  });
  /** Why the search was not sent, written when drawn (it follows a change of language). */
  const [error, setError] = useState<(() => string) | null>(null);
  const [favouriteMessage, setFavouriteMessage] = useState<(() => string) | null>(null);
  const [busy, setBusy] = useState(false);
  const serviceDates = status?.timetable.serviceDates ?? [];
  const coverage = timetableCoverage(serviceDates);
  const engineKey = status === null ? null : ENGINE_STATE_TEXT[status.engineState];
  const engineNote = engineKey === null ? null : t(engineKey);
  // The station list arrives after the screen: pick up the last search's stations then.
  const shownFrom = from ?? byId(app.search?.query.from);
  const shownTo = to ?? byId(app.search?.query.to);
  const searchable = app.searchableStations;
  const recent = app.recentStations
    .map((id) => searchable.find((s) => s.id === id) ?? null)
    .filter((s): s is StationOption => s !== null);
  const favourites = app.favourites ?? [];
  const locatable = canLocate() && searchable.some((s) => s.lat !== null && !s.nearestExcluded);

  const changeWhen = (next: When, source: 'day' | 'time'): void => {
    if (next.kind === 'now') {
      setWhen(next);
      return;
    }
    let chosen = next.pick;
    if (source === 'time') {
      setPickChosen(true);
    } else if (!pickChosen) {
      const fresh = defaultPick(app.now());
      chosen = { ...next.pick, hour: fresh.hour, minute: fresh.minute };
    }
    // The hour the clocks skip in spring cannot be picked: the next hour instead.
    chosen = existingPick(chosen);
    setPick(chosen);
    setWhen({ kind: 'at', pick: chosen });
  };

  const changeMode = (next: TimeMode): void => {
    setMode(next);
    if (next === 'arrive' && when.kind === 'now') {
      // Arriving "now" means nothing: start an hour ahead, on a 5-minute mark.
      const ahead = defaultPick(app.now() + 3600);
      setPick(ahead);
      setWhen({ kind: 'at', pick: ahead });
    }
  };

  /** Puts a station "Use my location" found into a field, saying what it is. */
  const takeNearby = (field: Field, found: Nearby, alternative: Nearby | null): void => {
    (field === 'from' ? setFrom : setTo)(found.station);
    setNotes((n) => ({ ...n, [field]: { kind: 'found', ...found, alternative } }));
  };

  const findNearest = (field: Field): void => {
    setNotes((n) => ({ ...n, [field]: { kind: 'locating' } }));
    locate().then(
      (here) => {
        const nearest = nearestStops(searchable, here);
        if (nearest === null) {
          setNotes((n) => ({ ...n, [field]: { kind: 'none' } }));
          return;
        }
        takeNearby(field, nearest.stop, nearest.station);
      },
      (e: unknown) => {
        const problem = e instanceof LocationFailure ? e.problem : 'unavailable';
        setNotes((n) => ({ ...n, [field]: { kind: 'problem', problem } }));
      },
    );
  };

  const search = async (fromId: string, toId: string, time: SearchTime): Promise<void> => {
    setError(null);
    setBusy(true);
    try {
      await app.runSearch(fromId, toId, time);
      navigate({ name: 'results' });
    } catch (err) {
      setError(() => () => failureText(err));
    } finally {
      setBusy(false);
    }
  };

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (shownFrom === null || shownTo === null) {
      setError(() => () => t('search.chooseBoth'));
      return;
    }
    if (shownFrom.id === shownTo.id) {
      setError(() => () => t('search.sameStation'));
      return;
    }
    const at = when.kind === 'now' ? app.now() : pickEpoch(when.pick);
    if (at === null) {
      setError(() => () => t('search.timeMissing'));
      return;
    }
    if (coverage !== null && !isCovered(serviceDates, at)) {
      const leavingNow = when.kind === 'now';
      setError(() => () => {
        const range = timetableCoverage(serviceDates)?.label ?? '';
        return leavingNow
          ? t('search.outsideNow', { range })
          : t('search.outsideChosen', { range });
      });
      return;
    }
    await search(
      shownFrom.id,
      shownTo.id,
      mode === 'arrive' ? { arriveBy: at } : { departAfter: at },
    );
  };

  const searchFavourite = (f: FavouriteView): void => {
    const now = app.now();
    if (coverage !== null && !isCovered(serviceDates, now)) {
      setError(
        () => () => t('search.outsideNow', { range: timetableCoverage(serviceDates)?.label ?? '' }),
      );
      return;
    }
    void search(f.fromId, f.toId, { departAfter: now });
  };

  const pairSaved =
    shownFrom !== null &&
    shownTo !== null &&
    favourites.some((f) => f.fromId === shownFrom.id && f.toId === shownTo.id);
  const canSave =
    app.favourites !== null &&
    shownFrom !== null &&
    shownTo !== null &&
    shownFrom.id !== shownTo.id &&
    !pairSaved;
  const full = favourites.length >= FAVOURITE_LIMITS.maxItems;

  const saveFavourite = async (): Promise<void> => {
    if (shownFrom === null || shownTo === null) {
      return;
    }
    const list = [
      ...favourites.map(({ fromId, toId, label }) => ({ fromId, toId, label })),
      { fromId: shownFrom.id, toId: shownTo.id, label: null },
    ];
    try {
      await app.saveFavourites(list);
      setFavouriteMessage(() => () => t('favourites.saved'));
    } catch (err) {
      setFavouriteMessage(() => () => t('favourites.notSaved', { reason: failureText(err) }));
    }
  };

  const fromNote = notes.from;
  const toNote = notes.to;
  return (
    <section className="screen search-screen" aria-labelledby="search-title">
      <h2 id="search-title">{t('search.title')}</h2>
      {serverError !== null && (
        <div className="server-problem">
          <p className="error" role="alert">
            {serverError}
          </p>
          <button
            type="button"
            className="button subtle"
            disabled={loading}
            onClick={() => void app.refreshServer()}
          >
            {loading ? t('common.trying') : t('common.tryAgain')}
          </button>
        </div>
      )}
      {serverError === null && stations.length === 0 && loading && (
        <p role="status">{t('search.loadingStations')}</p>
      )}
      {engineNote !== null && <p className="note">{engineNote}</p>}
      <FavouritesRow
        favourites={favourites}
        stations={stations}
        busy={busy}
        onSearch={searchFavourite}
      />
      {app.favouritesError !== null && (
        <p className="sub">{t('favourites.loadFailed', { reason: app.favouritesError })}</p>
      )}
      <form className="search-form" onSubmit={(e) => void submit(e)} noValidate>
        <div className="stations">
          <StationPicker
            label={t('search.from')}
            stations={searchable}
            value={shownFrom}
            onChange={(s) => {
              setFrom(s);
              setNotes((n) => ({ ...n, from: null }));
            }}
            recent={recent}
            {...(locatable ? { onLocate: () => findNearest('from') } : {})}
            note={
              fromNote === null
                ? null
                : noteText(fromNote, (found) => takeNearby('from', found, null))
            }
          />
          <button
            type="button"
            className="button subtle swap"
            aria-label={t('search.swap')}
            title={t('search.swap')}
            onClick={() => {
              setFrom(shownTo);
              setTo(shownFrom);
              setNotes({ from: notes.to, to: notes.from });
            }}
          >
            <span aria-hidden="true">⇅</span>
          </button>
          <StationPicker
            label={t('search.to')}
            stations={searchable}
            value={shownTo}
            onChange={(s) => {
              setTo(s);
              setNotes((n) => ({ ...n, to: null }));
            }}
            recent={recent}
            {...(locatable ? { onLocate: () => findNearest('to') } : {})}
            note={
              toNote === null ? null : noteText(toNote, (found) => takeNearby('to', found, null))
            }
          />
        </div>
        {(fromNote?.kind === 'found' || toNote?.kind === 'found') && (
          <p className="sub">{t('search.location.private')}</p>
        )}
        {(canSave || pairSaved) && (
          <div className="favourite-save">
            {pairSaved ? (
              <p className="sub">
                <span aria-hidden="true">★ </span>
                {t('favourites.isFavourite')}
              </p>
            ) : (
              <button
                type="button"
                className="button subtle"
                disabled={full}
                onClick={() => void saveFavourite()}
              >
                <span aria-hidden="true">☆ </span>
                {t('favourites.add')}
              </button>
            )}
            {full && !pairSaved && (
              <p className="sub">{t('favourites.full', { max: FAVOURITE_LIMITS.maxItems })}</p>
            )}
          </div>
        )}
        {favouriteMessage !== null && (
          <p className="sub" role="status">
            {favouriteMessage()}
          </p>
        )}
        <TimePicker
          days={pickerDays(app.now(), serviceDates)}
          covered={(date) => serviceDates.length === 0 || serviceDates.includes(date)}
          when={when}
          pick={pick}
          onChange={changeWhen}
          mode={mode}
          onMode={changeMode}
        />
        {coverage !== null && (
          <p className="sub">{t('search.coverage', { range: coverage.label })}</p>
        )}
        <ProfileChips
          profiles={app.profiles}
          value={app.activeProfileId}
          onChange={(id) => void app.setActiveProfile(id)}
        />
        {app.profilesError !== null && (
          <p className="error" role="alert">
            {app.profilesError}
          </p>
        )}
        {error !== null && (
          <p className="error" role="alert">
            {error()}
          </p>
        )}
        <SlowSearchNote busy={busy} />
        <div className="bottom-actions">
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? t('search.searching') : t('search.go')}
          </button>
        </div>
      </form>
    </section>
  );
}
