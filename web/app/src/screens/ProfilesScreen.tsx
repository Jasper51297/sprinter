/**
 * Screen 6a: the four mobility profiles, stored on the server with your account. Every personal
 * value is editable. The operator's door-close lead itself is not, but whether your plans
 * respect it is a switch per profile, off by default (decision M11, CLAUDE.md rule 7).
 */
import type { MobilityProfile, ProfileId } from '@sprinter/contracts';
import { useState, type FormEvent } from 'react';
import { ProfileChips } from '../components/ProfileChips.tsx';
import {
  ESCALATOR_SPEED,
  FLOOR_PERCENT,
  PROFILE_FIELDS,
  validateProfile,
  type NumericProfileKey,
} from '../domain/profiles.ts';
import { MODE_LABEL } from '../domain/present.ts';
import { failureText } from '../engine/http.ts';
import { useApp } from '../state.tsx';

type Draft = Record<NumericProfileKey | 'escalatorSpeed' | 'floorPercent', string> & {
  escalatorMode: MobilityProfile['escalator']['mode'];
  floorOn: boolean;
  respectWhistle: boolean;
};

function toDraft(p: MobilityProfile): Draft {
  return {
    flatPaceMps: String(p.flatPaceMps),
    stairUpMps: String(p.stairUpMps),
    stairDownMps: String(p.stairDownMps),
    alightS: String(p.alightS),
    personalReserveS: String(p.personalReserveS),
    escalatorMode: p.escalator.mode,
    escalatorSpeed: String(p.escalator.addedSpeedMps),
    floorOn: p.confidenceFloor !== null,
    floorPercent: String(Math.round((p.confidenceFloor ?? 0.7) * 100)),
    respectWhistle: p.respectDoorCloseLead === true,
  };
}

const num = (s: string): number => (s.trim() === '' ? Number.NaN : Number(s.replace(',', '.')));

function fromDraft(base: MobilityProfile, d: Draft): MobilityProfile {
  return {
    ...base,
    flatPaceMps: num(d.flatPaceMps),
    stairUpMps: num(d.stairUpMps),
    stairDownMps: num(d.stairDownMps),
    alightS: num(d.alightS),
    personalReserveS: num(d.personalReserveS),
    escalator: {
      mode: d.escalatorMode,
      addedSpeedMps: d.escalatorMode === 'stand' ? 0 : num(d.escalatorSpeed),
    },
    confidenceFloor: d.floorOn ? num(d.floorPercent) / 100 : null,
    respectDoorCloseLead: d.respectWhistle,
  };
}

function ProfileForm(props: { readonly profile: MobilityProfile; readonly onReset: () => void }) {
  const app = useApp();
  const [draft, setDraft] = useState<Draft>(() => toDraft(props.profile));
  const [errors, setErrors] = useState<string[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<Draft>): void => {
    setDraft((d) => ({ ...d, ...patch }));
    setMessage(null);
  };
  const save = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    const next = fromDraft(props.profile, draft);
    const problems = validateProfile(next);
    setErrors(problems);
    if (problems.length === 0) {
      setBusy(true);
      try {
        await app.saveProfile(next);
        setMessage(`${props.profile.label} saved on your Sprinter server.`);
      } catch (err) {
        setErrors([`Not saved: ${failureText(err)}`]);
      } finally {
        setBusy(false);
      }
    }
  };
  const reset = async (): Promise<void> => {
    setBusy(true);
    try {
      await app.resetProfile(props.profile.id);
      props.onReset();
    } catch (err) {
      setErrors([`Not reset: ${failureText(err)}`]);
      setBusy(false);
    }
  };
  const doorCloseLeadS = app.server.status?.doorCloseLeadS ?? {};
  const leads = Object.entries(doorCloseLeadS);
  const whistleS = doorCloseLeadS['rail'] ?? 20;
  return (
    <form className="profile-form" onSubmit={(e) => void save(e)} noValidate>
      {PROFILE_FIELDS.map((f) => (
        <label key={f.key} className="field">
          <span>
            {f.label} ({f.unit})
          </span>
          <input
            type="number"
            inputMode="decimal"
            min={f.min}
            max={f.max}
            step={f.step}
            value={draft[f.key]}
            onChange={(e) => set({ [f.key]: e.target.value })}
          />
          <span className="sub">{f.help}</span>
        </label>
      ))}
      <label className="field">
        <span>Escalators</span>
        <select
          value={draft.escalatorMode}
          onChange={(e) =>
            set({ escalatorMode: e.target.value as MobilityProfile['escalator']['mode'] })
          }
        >
          <option value="stand">Stand</option>
          <option value="walk">Walk up/down</option>
          <option value="run">Run up/down</option>
        </select>
      </label>
      {draft.escalatorMode !== 'stand' && (
        <label className="field">
          <span>Your speed on top of the escalator (m/s)</span>
          <input
            type="number"
            inputMode="decimal"
            min={ESCALATOR_SPEED.min}
            max={ESCALATOR_SPEED.max}
            step={ESCALATOR_SPEED.step}
            value={draft.escalatorSpeed}
            onChange={(e) => set({ escalatorSpeed: e.target.value })}
          />
        </label>
      )}
      <label className="field checkbox">
        <input
          type="checkbox"
          checked={draft.floorOn}
          onChange={(e) => set({ floorOn: e.target.checked })}
        />
        <span>Hide bets with a known chance below a floor</span>
      </label>
      {draft.floorOn && (
        <label className="field">
          <span>Confidence floor (%)</span>
          <input
            type="number"
            inputMode="numeric"
            min={FLOOR_PERCENT.min}
            max={FLOOR_PERCENT.max}
            step={1}
            value={draft.floorPercent}
            onChange={(e) => set({ floorPercent: e.target.value })}
          />
        </label>
      )}
      <label className="field checkbox">
        <input
          type="checkbox"
          checked={draft.respectWhistle}
          onChange={(e) => set({ respectWhistle: e.target.checked })}
        />
        <span>Respect the NS whistle (no boarding in the last {whistleS} s before departure)</span>
      </label>
      <p className="sub" id="whistle-help">
        Off: Sprinter may suggest a change that only works by boarding after the whistle, always
        with a warning. Official options and fallbacks always respect it.
        {leads.length > 0 &&
          ` Doors close: ${leads.map(([mode, s]) => `${MODE_LABEL[mode as keyof typeof MODE_LABEL]} ${s} s`).join(', ')}.`}
      </p>
      {errors.length > 0 && (
        <ul className="error" role="alert">
          {errors.map((er) => (
            <li key={er}>{er}</li>
          ))}
        </ul>
      )}
      {message !== null && (
        <p className="note" role="status">
          {message}
        </p>
      )}
      <div className="bottom-actions">
        <button type="submit" className="button primary" disabled={busy}>
          Save {props.profile.label}
        </button>
        <button
          type="button"
          className="button subtle"
          disabled={busy}
          onClick={() => void reset()}
        >
          Reset to defaults
        </button>
      </div>
    </form>
  );
}

export function ProfilesScreen() {
  const app = useApp();
  // The profile being edited: the one searches use, until you pick another.
  const [picked, setPicked] = useState<ProfileId | null>(null);
  const editing = picked ?? app.activeProfileId;
  // Bumped on reset so the form re-reads the defaults; saving keeps the form (and its message).
  const [resets, setResets] = useState(0);
  const profile = app.profiles[editing];
  return (
    <section className="screen profiles-screen" aria-labelledby="profiles-title">
      <h2 id="profiles-title">Profiles</h2>
      <p className="sub">
        Starting values; Sprinter learns from your logged outcomes. Your profiles are stored on your
        Sprinter server with your account, so they follow you to another phone. Searches use{' '}
        <strong>{app.profiles[app.activeProfileId].label}</strong>.
      </p>
      {!app.profilesLoaded && (
        <p role="status">
          {app.server.error === null
            ? 'Loading your profiles…'
            : 'Your profiles could not be loaded: these are the defaults.'}
        </p>
      )}
      {app.profilesError !== null && (
        <p className="error" role="alert">
          {app.profilesError}
        </p>
      )}
      <ProfileChips
        profiles={app.profiles}
        value={editing}
        onChange={setPicked}
        legend="Profile to edit"
        name="edit-profile"
      />
      {editing !== app.activeProfileId && (
        <button
          type="button"
          className="button subtle"
          onClick={() => void app.setActiveProfile(editing)}
        >
          Use {profile.label} for searches
        </button>
      )}
      {app.profilesLoaded && (
        <ProfileForm
          key={`${editing}:${resets}`}
          profile={profile}
          onReset={() => setResets((n) => n + 1)}
        />
      )}
    </section>
  );
}
