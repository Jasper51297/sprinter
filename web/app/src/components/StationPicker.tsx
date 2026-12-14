/**
 * Station field with a filtered list of matching stations (`/api/station-options`: the
 * complexes of the server's timetable).
 * Type part of a name or the station code ("ut", "rotterdam c").
 */
import { useId, useMemo, useState } from 'react';
import type { StationOption } from '@sprinter/contracts';
import { t } from '../i18n/index.ts';

const fold = (s: string): string => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();

/** Best matches first: exact code, name prefix, word prefix, then anywhere in the name. */
export function matchStations(
  stations: readonly StationOption[],
  query: string,
  limit = 8,
): StationOption[] {
  const q = fold(query);
  if (q === '') {
    return [];
  }
  const scored: { s: StationOption; score: number }[] = [];
  for (const s of stations) {
    const name = fold(s.name);
    const code = s.code === null ? '' : fold(s.code);
    const score =
      code === q
        ? 0
        : name.startsWith(q)
          ? 1
          : name.split(/[\s-]+/).some((w) => w.startsWith(q))
            ? 2
            : name.includes(q)
              ? 3
              : -1;
    if (score >= 0) {
      scored.push({ s, score });
    }
  }
  return scored
    .sort((a, b) => a.score - b.score)
    .slice(0, limit)
    .map((x) => x.s);
}

export function StationPicker(props: {
  readonly label: string;
  readonly stations: readonly StationOption[];
  readonly value: StationOption | null;
  readonly onChange: (station: StationOption) => void;
}) {
  const id = useId();
  const listId = `${id}-list`;
  const [draft, setDraft] = useState<string | null>(null);
  const editing = draft !== null;
  const matches = useMemo(
    () => (draft === null ? [] : matchStations(props.stations, draft)),
    [props.stations, draft],
  );
  const choose = (s: StationOption): void => {
    props.onChange(s);
    setDraft(null);
  };
  return (
    <div className="station-picker">
      <label htmlFor={id}>{props.label}</label>
      <input
        id={id}
        type="search"
        inputMode="search"
        autoComplete="off"
        spellCheck={false}
        placeholder={t('search.station.placeholder')}
        value={editing ? draft : (props.value?.name ?? '')}
        aria-controls={listId}
        aria-expanded={editing && matches.length > 0}
        onFocus={() => setDraft('')}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => setDraft(null)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            setDraft(null);
          } else if (e.key === 'Enter' && matches[0] !== undefined) {
            e.preventDefault();
            choose(matches[0]);
          }
        }}
      />
      {editing && matches.length > 0 && (
        <ul
          id={listId}
          className="station-list"
          aria-label={t('search.station.matches', { field: props.label })}
        >
          {matches.map((s) => (
            <li key={s.id}>
              <button
                type="button"
                // Keep focus in the field so the tap registers before the list closes.
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => choose(s)}
              >
                {s.name}
                {s.code !== null && <span className="code"> {s.code.toUpperCase()}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
