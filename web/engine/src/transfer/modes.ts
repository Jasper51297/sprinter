/** Mode look-ups shared by the transfer models: a trip's mode, door-close lead, NS-style defaults. */
import type { Mode, ModeConfig } from '@sprinter/contracts';
import type { Complex, Platform, Route, TimetableSnapshot } from '../contracts.ts';
import { GATE_S } from './constants.ts';

const TRIP_MODES = new WeakMap<TimetableSnapshot, readonly Mode[]>();

/** Every trip's mode, computed once per snapshot. */
export function tripModesOf(snapshot: TimetableSnapshot): readonly Mode[] {
  let modes = TRIP_MODES.get(snapshot);
  if (modes === undefined) {
    modes = snapshot.trips.map((t) => (snapshot.routes[t.routeIdx] as Route).mode);
    TRIP_MODES.set(snapshot, modes);
  }
  return modes;
}

/** The mode of a trip; for "no trip" (index -1) the mode of the platform instead. */
export function tripMode(snapshot: TimetableSnapshot, tripIdx: number, platformIdx: number): Mode {
  return tripModesOf(snapshot)[tripIdx] ?? (snapshot.platforms[platformIdx] as Platform).mode;
}

/**
 * Seconds before the published departure after which boarding is no longer allowed, for the
 * onward trip's mode (NS: 20 s, the whistle). A mode missing from the config gets the largest
 * configured lead: never plan boarding after the whistle (CLAUDE.md rule 7).
 */
export function doorLeadS(modes: ModeConfig, mode: Mode): number {
  const settings = modes.modes.find((m) => m.mode === mode);
  return settings === undefined
    ? Math.max(...modes.modes.map((m) => m.door_close_lead_s))
    : settings.door_close_lead_s;
}

/** Ticket gates between rail and metro (decision M7); none within one mode. */
export function gatesS(inMode: Mode, outMode: Mode): number {
  return (inMode === 'rail' && outMode === 'metro') || (inMode === 'metro' && outMode === 'rail')
    ? GATE_S
    : 0;
}

/** Steps 2–3 of the conservative model: the change time when no official rule applies. */
export function defaultChangeS(
  modes: ModeConfig,
  complex: Complex,
  inMode: Mode,
  outMode: Mode,
): number {
  if (inMode === outMode) {
    if (inMode === 'rail' && complex.standardChangeS !== null) {
      return complex.standardChangeS;
    }
    for (const settings of modes.modes) {
      if (settings.mode === inMode) {
        return settings.conservative_change_s;
      }
    }
  }
  return modes.cross_mode_change_s;
}

/** Where `defaultChangeS` took its time from, in words (for the estimate's assumptions). */
export function describeDefaultChange(
  modes: ModeConfig,
  complex: Complex,
  inMode: Mode,
  outMode: Mode,
): string {
  const seconds = defaultChangeS(modes, complex, inMode, outMode);
  const source =
    inMode !== outMode || !modes.modes.some((m) => m.mode === inMode)
      ? `change between ${inMode} and ${outMode}`
      : inMode === 'rail' && complex.standardChangeS !== null
        ? `NS standard change time at ${complex.name}`
        : `default for ${inMode} without an official station time`;
  return `official NS-style change time: ${seconds} s (${source})`;
}
