/**
 * Station field with a list of matching stations (`/api/station-options`: the complexes of the
 * server's timetable). Type part of a name, the station code ("ut", "asd"), another name the
 * station is known by, with a typo or two (`domain/stations.ts`). With the field empty, the list
 * shows the stations of your latest searches. The number of matches is announced to screen
 * readers.
 *
 * The field is a combobox: the list is a listbox whose options the arrow keys move through while
 * focus stays in the field (`aria-activedescendant`); Enter takes the option pointed at, or the
 * first; Escape closes the list. A tap on an option takes it.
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
  const optionId = (i: number): string => `${id}-option-${i}`;
  const [draft, setDraft] = useState<string | null>(null);
  /** The option the arrow keys point at; -1: none (Enter takes the first). */
  const [active, setActive] = useState(-1);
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
  const open = editing && shown.length > 0;
  const current = open && active >= 0 && active < shown.length ? active : -1;
  const edit = (value: string | null): void => {
    setDraft(value);
    setActive(-1);
  };
  const choose = (s: StationOption): void => {
    props.onChange(s);
    edit(null);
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
        onFocus={() => edit('')}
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
          } else if (e.key === 'Enter' && open && (current >= 0 || draft !== '')) {
            e.preventDefault();
            const pick = shown[current >= 0 ? current : 0];
            if (pick !== undefined) {
              choose(pick.station);
            }
          }
        }}
      />
      {editing && draft !== '' && (
        <p className="visually-hidden" role="status">
          {t('search.station.count', { count: matches.length })}
        </p>
      )}
      {open && showRecent && (
        <p className="list-heading" aria-hidden="true">
          {t('search.station.recent')}
        </p>
      )}
      <ul id={listId} role="listbox" className="station-list" aria-label={listLabel} hidden={!open}>
        {open &&
          shown.map(({ station: s, alias }, i) => (
            <li
              key={s.id}
              id={optionId(i)}
              role="option"
              aria-selected={i === current}
              className={i === current ? 'active' : undefined}
              // Keep focus in the field so the tap registers before the list closes.
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(s)}
            >
              {s.name}
              {alias !== null && <span className="alias"> ({alias})</span>}
              {s.code !== null && <span className="code"> {s.code.toUpperCase()}</span>}
            </li>
          ))}
      </ul>
    </div>
  );
}
