/**
 * When to leave: "Now" (the exact current time), or a day chip (Today, Tomorrow, then each later
 * day the timetable covers) with an hour and a minute in 5-minute steps, in Amsterdam time.
 * The selects are the browser's own, which phones show as wheels.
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
  /** Offer "Now" (not when arriving by a time). */
  readonly allowNow?: boolean;
}) {
  const id = useId();
  const { when, pick } = props;
  const name = `${id}-day`;
  const at = (next: PickedTime): void => props.onChange({ kind: 'at', pick: next });
  return (
    <fieldset className="when">
      <legend>{t('search.when')}</legend>
      <div className="chips day-chips">
        {props.allowNow !== false && (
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
