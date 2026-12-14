/**
 * Station field with a list of matching stations (`/api/station-options`: the complexes of the
 * server's timetable). Type part of a name, the station code ("ut", "asd"), another name the
 * station is known by, with a typo or two (`domain/stations.ts`). With the field empty, the list
 * shows the stations of your latest searches. The number of matches is announced to screen
 * readers.
 */
import { useId, useMemo, useState } from 'react';
import type { StationOption } from '@sprinter/contracts';
import { findStations, type StationMatch } from '../domain/stations.ts';
import { t } from '../i18n/index.ts';

export { matchStations } from '../domain/stations.ts';

export function StationPicker(props: {
  readonly label: string;
  readonly stations: readonly StationOption[];
  readonly value: StationOption | null;
  readonly onChange: (station: StationOption) => void;
  /** The stations of the latest searches, newest first; shown while the field is empty. */
  readonly recent?: readonly StationOption[];
}) {
  const id = useId();
  const listId = `${id}-list`;
  const [draft, setDraft] = useState<string | null>(null);
  const editing = draft !== null;
  const recent = props.recent ?? [];
  const showRecent = draft === '' && recent.length > 0;
  const matches = useMemo(
    (): StationMatch<StationOption>[] =>
      draft === null ? [] : findStations(props.stations, draft),
    [props.stations, draft],
  );
  const shown: StationMatch<StationOption>[] = showRecent
    ? recent.map((station) => ({ station, alias: null }))
    : matches;
  const choose = (s: StationOption): void => {
    props.onChange(s);
    setDraft(null);
  };
  const open = editing && shown.length > 0;
  return (
    <div className="station-picker">
      <label htmlFor={id}>{props.label}</label>
      <input
        id={id}
        type="search"
        inputMode="search"
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        enterKeyHint="go"
        placeholder={t('search.station.placeholder')}
        value={editing ? draft : (props.value?.name ?? '')}
        aria-controls={listId}
        aria-expanded={open}
        onFocus={() => setDraft('')}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => setDraft(null)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            setDraft(null);
          } else if (e.key === 'Enter' && shown[0] !== undefined && draft !== '') {
            e.preventDefault();
            choose(shown[0].station);
          }
        }}
      />
      {editing && draft !== '' && (
        <p className="visually-hidden" role="status">
          {t('search.station.count', { count: matches.length })}
        </p>
      )}
      {open && (
        <ul
          id={listId}
          className="station-list"
          aria-label={
            showRecent
              ? t('search.station.recent')
              : t('search.station.matches', { field: props.label })
          }
        >
          {showRecent && (
            <li className="list-heading" aria-hidden="true">
              {t('search.station.recent')}
            </li>
          )}
          {shown.map(({ station: s, alias }) => (
            <li key={s.id}>
              <button
                type="button"
                // Keep focus in the field so the tap registers before the list closes.
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => choose(s)}
              >
                {s.name}
                {alias !== null && <span className="alias"> ({alias})</span>}
                {s.code !== null && <span className="code"> {s.code.toUpperCase()}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
