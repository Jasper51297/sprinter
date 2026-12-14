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
  fieldHelp,
  fieldLabel,
  PROFILE_FIELDS,
  profileLabel,
  validateProfile,
  type NumericProfileKey,
} from '../domain/profiles.ts';
import { failureText } from '../engine/http.ts';
import { t, type Key } from '../i18n/index.ts';
import { Trans } from '../i18n/react.tsx';
import { useApp } from '../state.tsx';

const MODE_KEY = {
  rail: 'profiles.mode.rail',
  metro: 'profiles.mode.metro',
  tram: 'profiles.mode.tram',
  bus: 'profiles.mode.bus',
  ferry: 'profiles.mode.ferry',
} as const satisfies Record<string, Key>;

/** A mode's name in the active language ('Train'), or the mode as the server named it. */
function modeName(mode: string): string {
  return mode in MODE_KEY ? t(MODE_KEY[mode as keyof typeof MODE_KEY]) : mode;
}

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
        setMessage(t('profiles.saved', { profile: profileLabel(props.profile) }));
      } catch (err) {
        setErrors([t('profiles.notSaved', { error: failureText(err) })]);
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
      setErrors([t('profiles.notReset', { error: failureText(err) })]);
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
          <span>{t('profiles.field.withUnit', { label: fieldLabel(f.key), unit: f.unit })}</span>
          <input
            type="number"
            inputMode="decimal"
            min={f.min}
            max={f.max}
            step={f.step}
            value={draft[f.key]}
            onChange={(e) => set({ [f.key]: e.target.value })}
          />
          <span className="sub">{fieldHelp(f.key)}</span>
        </label>
      ))}
      <label className="field">
        <span>{t('profiles.escalators')}</span>
        <select
          value={draft.escalatorMode}
          onChange={(e) =>
            set({ escalatorMode: e.target.value as MobilityProfile['escalator']['mode'] })
          }
        >
          <option value="stand">{t('profiles.escalator.stand')}</option>
          <option value="walk">{t('profiles.escalator.walk')}</option>
          <option value="run">{t('profiles.escalator.run')}</option>
        </select>
      </label>
      {draft.escalatorMode !== 'stand' && (
        <label className="field">
          <span>{t('profiles.escalatorSpeed')}</span>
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
        <span>{t('profiles.floorOn')}</span>
      </label>
      {draft.floorOn && (
        <label className="field">
          <span>{t('profiles.floor')}</span>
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
        <span>{t('profiles.whistle', { s: whistleS })}</span>
      </label>
      <p className="sub" id="whistle-help">
        {t('profiles.whistleHelp')}
        {leads.length > 0 &&
          ` ${t('profiles.doorsClose', {
            list: leads
              .map(([mode, s]) => t('profiles.doorLead', { mode: modeName(mode), s: s ?? '?' }))
              .join(', '),
          })}`}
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
          {t('profiles.save', { profile: profileLabel(props.profile) })}
        </button>
        <button
          type="button"
          className="button subtle"
          disabled={busy}
          onClick={() => void reset()}
        >
          {t('profiles.reset')}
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
      <h2 id="profiles-title">{t('profiles.title')}</h2>
      <p className="sub">
        <Trans
          k="profiles.intro"
          params={{ profile: <strong>{profileLabel(app.profiles[app.activeProfileId])}</strong> }}
        />
      </p>
      {!app.profilesLoaded && (
        <p role="status">
          {app.server.error === null ? t('profiles.loading') : t('profiles.loadFailed')}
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
        legend={t('profiles.editLegend')}
        name="edit-profile"
      />
      {editing !== app.activeProfileId && (
        <button
          type="button"
          className="button subtle"
          onClick={() => void app.setActiveProfile(editing)}
        >
          {t('profiles.use', { profile: profileLabel(profile) })}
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
