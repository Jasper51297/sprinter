/**
 * Station field with a list of matching stations (`/api/station-options`: the complexes of the
 * server's timetable, train stations and metro, tram and bus stops). Type part of a name, the
 * station code ("ut", "asd"), another name the station is known by, with a typo or two
 * (`domain/stations.ts`); on an equal match train stations come first. Each entry shows a train
 * station's code, or the modes of a stop that is not a train station ("Tram · Bus"). With the
 * field empty, the list shows the stations of your latest searches. The number of matches is
 * announced to screen readers.
 *
 * The field is a combobox: the list is a listbox whose options the arrow keys move through while
 * focus stays in the field (`aria-activedescendant`); Enter takes the option pointed at, or the
 * first; Escape closes the list. A tap on an option takes it.
 *
 * With `onLocate`, the empty field's list starts with "Use my location": the screen works out the
 * nearest stop on the phone (`domain/location.ts`) and says what it found under the field, with a
 * button for the nearest train station when that is another one.
 */
import { useId, useMemo, useRef, useState } from 'react';
import type { StationOption } from '@sprinter/contracts';
import { modesText } from '../domain/present.ts';
import { findStations, isTrainStation, type StationMatch } from '../domain/stations.ts';
import { t } from '../i18n/index.ts';

/** A stop's modes ('Tram · Bus'), for a stop that is not a train station; null otherwise. */
function stopKind(station: StationOption): string | null {
  const text = isTrainStation(station) ? '' : modesText(station.modes);
  return text === '' ? null : text;
}

export { matchStations } from '../domain/stations.ts';

/**
 * A line under the field: what "Use my location" found, or why it could not; with `action`, a
 * button after it (take the nearest train station instead).
 */
export interface StationNote {
  readonly text: string;
  readonly problem: boolean;
  readonly action?: { readonly label: string; readonly onClick: () => void };
}

export function StationPicker(props: {
  readonly label: string;
  readonly stations: readonly StationOption[];
  readonly value: StationOption | null;
  readonly onChange: (station: StationOption) => void;
  /** The stations of the latest searches, newest first; shown while the field is empty. */
  readonly recent?: readonly StationOption[];
  /** Offer "Use my location" in the empty field's list. */
  readonly onLocate?: () => void;
  /** A line under the field (what "Use my location" found, or why it could not). */
  readonly note?: StationNote | null;
}) {
  const id = useId();
  const listId = `${id}-list`;
  const optionId = (i: number): string => `${id}-option-${i}`;
  const [draft, setDraft] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const chosenName = props.value?.name ?? '';
  /** The option the arrow keys point at; -1: none (Enter takes the first). */
  const [active, setActive] = useState(-1);
  const editing = draft !== null;
  const recent = props.recent ?? [];
  /** Nothing typed: the field shows the chosen station, or was emptied. */
  const untouched = draft === chosenName || draft === '';
  const showRecent = untouched && recent.length > 0;
  const showLocate = untouched && props.onLocate !== undefined;
  const matches = useMemo(
    (): StationMatch<StationOption>[] =>
      draft === null || draft === chosenName || draft === ''
        ? []
        : findStations(props.stations, draft),
    [props.stations, draft, chosenName],
  );
  const stationsShown: StationMatch<StationOption>[] = showRecent
    ? recent.map((station) => ({ station, alias: null }))
    : matches;
  /** The list's entries: "Use my location" first when offered, then stations. */
  const shown: (StationMatch<StationOption> | null)[] = showLocate
    ? [null, ...stationsShown]
    : stationsShown;
  const open = editing && shown.length > 0;
  const current = open && active >= 0 && active < shown.length ? active : -1;
  const edit = (value: string | null): void => {
    setDraft(value);
    setActive(-1);
  };
  const choose = (entry: StationMatch<StationOption> | null): void => {
    edit(null);
    if (entry === null) {
      props.onLocate?.();
    } else {
      props.onChange(entry.station);
    }
  };
  const listLabel = showRecent
    ? t('search.station.recent')
    : t('search.station.matches', { field: props.label });
  return (
    <div className="station-picker">
      <label htmlFor={id}>{props.label}</label>
      <input
        id={id}
        type="text"
        role="combobox"
        inputMode="search"
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        enterKeyHint="go"
        placeholder={t('search.station.placeholder')}
        value={editing ? draft : (props.value?.name ?? '')}
        aria-autocomplete="list"
        aria-controls={listId}
        aria-expanded={open}
        aria-activedescendant={current >= 0 ? optionId(current) : undefined}
        ref={input}
        // Focus keeps the chosen station in the field (it is read out), selected, so typing
        // replaces it.
        onFocus={(e) => {
          edit(chosenName);
          e.currentTarget.select();
        }}
        // A tap on the field that already has focus (after a choice) opens the list again.
        onClick={() => {
          if (draft === null) {
            edit(chosenName);
            input.current?.select();
          }
        }}
        onChange={(e) => edit(e.target.value)}
        onBlur={() => edit(null)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            edit(null);
          } else if (e.key === 'ArrowDown' && open) {
            e.preventDefault();
            setActive((current + 1) % shown.length);
          } else if (e.key === 'ArrowUp' && open) {
            e.preventDefault();
            setActive(current <= 0 ? shown.length - 1 : current - 1);
          } else if (e.key === 'Enter' && open && (current >= 0 || !untouched)) {
            e.preventDefault();
            const pick = shown[current >= 0 ? current : 0];
            if (pick !== undefined) {
              choose(pick);
            }
          }
        }}
      />
      {/* Always in place, so its first text is announced. */}
      <p className="visually-hidden" role="status" id={`${id}-count`}>
        {editing && !untouched ? t('search.station.count', { count: matches.length }) : ''}
      </p>

      {open && showRecent && (
        <p className="list-heading" aria-hidden="true">
          {t('search.station.recent')}
        </p>
      )}
      <ul id={listId} role="listbox" className="station-list" aria-label={listLabel} hidden={!open}>
        {open &&
          shown.map((entry, i) => (
            <li
              key={entry === null ? 'locate' : entry.station.id}
              id={optionId(i)}
              role="option"
              aria-selected={i === current}
              className={
                [entry === null ? 'locate' : '', i === current ? 'active' : ''].join(' ').trim() ||
                undefined
              }
              // Keep focus in the field so the tap registers before the list closes.
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(entry)}
            >
              {entry === null ? (
                <>
                  <span aria-hidden="true">⌖ </span>
                  {t('search.location.use')}
                </>
              ) : (
                <>
                  {entry.station.name}
                  {entry.alias !== null && <span className="alias"> ({entry.alias})</span>}
                  {entry.station.code !== null && (
                    <span className="code"> {entry.station.code.toUpperCase()}</span>
                  )}
                  {stopKind(entry.station) !== null && (
                    <span className="kind"> {stopKind(entry.station)}</span>
                  )}
                </>
              )}
            </li>
          ))}
      </ul>
      {props.note != null && (
        <p
          className={props.note.problem ? 'station-note problem' : 'station-note'}
          role={props.note.problem ? 'alert' : 'status'}
        >
          {props.note.text}
        </p>
      )}
      {props.note?.action !== undefined && (
        <button
          type="button"
          className="button subtle station-alternative"
          onClick={props.note.action.onClick}
        >
          {props.note.action.label}
        </button>
      )}
    </div>
  );
}
