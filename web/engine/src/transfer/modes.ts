/** Mode look-ups shared by the transfer models: a trip's mode, door-close lead, NS-style defaults. */
import type { Mode, ModeConfig } from '@sprinter/contracts';
import type { Complex, Platform, Route, TimetableSnapshot } from '../contracts.ts';
import { GATE_S } from './constants.ts';

/** The mode of a trip; for "no trip" (index -1) the mode of the platform instead. */
export function tripMode(snapshot: TimetableSnapshot, tripIdx: number, platformIdx: number): Mode {
  const trip = snapshot.trips[tripIdx];
  if (trip !== undefined) {
    return (snapshot.routes[trip.routeIdx] as Route).mode;
  }
  return (snapshot.platforms[platformIdx] as Platform).mode;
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
  const pair = new Set([inMode, outMode]);
  return pair.has('rail') && pair.has('metro') ? GATE_S : 0;
}

/** Steps 2–3 of the conservative model: the change time when no official rule applies. */
export function defaultChangeS(
  modes: ModeConfig,
  complex: Complex,
  inMode: Mode,
  outMode: Mode,
): { readonly seconds: number; readonly why: string } {
  if (inMode === outMode) {
    if (inMode === 'rail' && complex.standardChangeS !== null) {
      return {
        seconds: complex.standardChangeS,
        why: `official NS-style change time: ${complex.standardChangeS} s (NS standard change time at ${complex.name})`,
      };
    }
    const settings = modes.modes.find((m) => m.mode === inMode);
    if (settings !== undefined) {
      return {
        seconds: settings.conservative_change_s,
        why: `official NS-style change time: ${settings.conservative_change_s} s (default for ${inMode} without an official station time)`,
      };
    }
  }
  return {
    seconds: modes.cross_mode_change_s,
    why: `official NS-style change time: ${modes.cross_mode_change_s} s (change between ${inMode} and ${outMode})`,
  };
}
