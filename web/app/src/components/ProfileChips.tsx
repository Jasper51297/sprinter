/** The profile chip row: which mobility profile the search uses. */
import type { ProfileId } from '@sprinter/contracts';
import { PROFILE_ORDER, profileLabel, type ProfileSet } from '../domain/profiles.ts';
import { t } from '../i18n/index.ts';

export function ProfileChips(props: {
  readonly profiles: ProfileSet;
  readonly value: ProfileId;
  readonly onChange: (id: ProfileId) => void;
  /** The group's name, already in the active language; default "Profile". */
  readonly legend?: string;
  readonly name?: string;
}) {
  return (
    <fieldset className="chips">
      <legend>{props.legend ?? t('profiles.chips.legend')}</legend>
      {PROFILE_ORDER.map((id) => (
        <label key={id} className="chip">
          <input
            type="radio"
            name={props.name ?? 'profile'}
            value={id}
            checked={props.value === id}
            onChange={() => props.onChange(id)}
          />
          <span>{profileLabel(props.profiles[id])}</span>
        </label>
      ))}
    </fieldset>
  );
}
