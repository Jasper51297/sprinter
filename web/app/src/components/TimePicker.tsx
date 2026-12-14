/**
 * When: "Leave at" or "Arrive by" (decision D24), then "Now" (the exact current time; only when
 * leaving) or a day chip (Today, Tomorrow, then each later day the timetable covers) with an hour
 * and a minute in 5-minute steps, in Amsterdam time. The selects are the browser's own, which
 * phones show as wheels.
 */
import { useId } from 'react';
import {
  PICKER_HOURS,
  PICKER_MINUTES,
  twoDigits,
  type PickedTime,
  type PickerDay,
} from '../domain/departure.ts';
import { formatServiceDate } from '../domain/time.ts';
import { t } from '../i18n/index.ts';

export type When = { readonly kind: 'now' } | { readonly kind: 'at'; readonly pick: PickedTime };

/** Whether the time is when to leave or when to arrive. */
export type TimeMode = 'leave' | 'arrive';

function dayLabel(day: PickerDay): string {
  switch (day.kind) {
    case 'today':
      return t('time.today');
    case 'tomorrow':
      return t('time.tomorrow');
    default:
      return formatServiceDate(day.date);
  }
}

export function TimePicker(props: {
  readonly days: readonly PickerDay[];
  readonly when: When;
  /** The time the selects show (also while "Now" is chosen, for when a day is tapped). */
  readonly pick: PickedTime;
  readonly onChange: (when: When) => void;
  readonly mode: TimeMode;
  readonly onMode: (mode: TimeMode) => void;
}) {
  const id = useId();
  const { when, pick } = props;
  const name = `${id}-day`;
  const modeName = `${id}-mode`;
  const at = (next: PickedTime): void => props.onChange({ kind: 'at', pick: next });
  return (
    <fieldset className="when">
      <legend>{t('search.when')}</legend>
      <div className="chips mode-chips" role="radiogroup" aria-label={t('search.mode.label')}>
        {(['leave', 'arrive'] as const).map((m) => (
          <label key={m} className="chip">
            <input
              type="radio"
              name={modeName}
              value={m}
              checked={props.mode === m}
              onChange={() => props.onMode(m)}
            />
            <span>{m === 'leave' ? t('search.mode.leave') : t('search.mode.arrive')}</span>
          </label>
        ))}
      </div>
      <div className="chips day-chips" role="radiogroup" aria-label={t('search.day')}>
        {props.mode === 'leave' && (
          <label className="chip">
            <input
              type="radio"
              name={name}
              value="now"
              checked={when.kind === 'now'}
              onChange={() => props.onChange({ kind: 'now' })}
            />
            <span>{t('search.now')}</span>
          </label>
        )}
        {props.days.map((day) => (
          <label key={day.date} className="chip">
            <input
              type="radio"
              name={name}
              value={day.date}
              checked={when.kind === 'at' && when.pick.date === day.date}
              onChange={() => at({ ...pick, date: day.date })}
            />
            <span>
              {dayLabel(day)}
              {day.kind !== 'later' && (
                <span className="visually-hidden">, {formatServiceDate(day.date)}</span>
              )}
            </span>
          </label>
        ))}
      </div>
      {when.kind === 'at' && (
        <div className="time-selects">
          <label>
            <span>{t('search.hour')}</span>
            <select
              value={pick.hour}
              onChange={(e) => at({ ...pick, hour: Number(e.target.value) })}
            >
              {PICKER_HOURS.map((h) => (
                <option key={h} value={h}>
                  {twoDigits(h)}
                </option>
              ))}
            </select>
          </label>
          <span className="time-colon" aria-hidden="true">
            :
          </span>
          <label>
            <span>{t('search.minute')}</span>
            <select
              value={pick.minute}
              onChange={(e) => at({ ...pick, minute: Number(e.target.value) })}
            >
              {PICKER_MINUTES.map((m) => (
                <option key={m} value={m}>
                  {twoDigits(m)}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
    </fieldset>
  );
}
