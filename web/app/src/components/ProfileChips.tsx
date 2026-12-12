/** The profile chip row: which mobility profile the search uses. */
import type { ProfileId } from '@sprinter/contracts';
import { PROFILE_ORDER, type ProfileSet } from '../domain/profiles.ts';

export function ProfileChips(props: {
  readonly profiles: ProfileSet;
  readonly value: ProfileId;
  readonly onChange: (id: ProfileId) => void;
  readonly legend?: string;
  readonly name?: string;
}) {
  return (
    <fieldset className="chips">
      <legend>{props.legend ?? 'Profile'}</legend>
      {PROFILE_ORDER.map((id) => (
        <label key={id} className="chip">
          <input
            type="radio"
            name={props.name ?? 'profile'}
            value={id}
            checked={props.value === id}
            onChange={() => props.onChange(id)}
          />
          <span>{props.profiles[id].label}</span>
        </label>
      ))}
    </fieldset>
  );
}
