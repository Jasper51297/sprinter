/**
 * Constants of the transfer model, exactly as listed in docs/transfer-model.md. Changing one is
 * a model change: update that document in the same commit, and never change one to make a
 * golden case pass (CLAUDE.md rule 5).
 */
import type { GeometrySource } from '@sprinter/contracts';

/** Belt speed of a typical Dutch escalator, m/s. */
export const ESCALATOR_BELT_MPS = 0.5;
/** Stepping on and off an escalator, including a short queue, s. */
export const ESCALATOR_ENTRY_S = 3;
/** One lift ride including the wait; deliberately pessimistic, s. */
export const LIFT_COST_S = 90;
/** Door-to-access-point walking on the platforms when there is no station artefact, m. */
export const HEURISTIC_ON_PLATFORM_M = 20;
/** Rail ↔ metro: check out and check in at the ticket gates, s (decision M7). */
export const GATE_S = 10;

/** Uncertainty (1 sd) of t_needed by geometry source, before shrinking with logged outcomes. */
export const SIGMA_BY_GEOMETRY_S: Readonly<Record<GeometrySource, number>> = {
  osm: 10,
  'osm+manual': 8,
  heuristic: 30,
};
/** σ shrinks as σ / sqrt(1 + n / CALIBRATION_SHRINK_N) with n logged outcomes for the pair. */
export const CALIBRATION_SHRINK_N = 5;

/** Heuristic geometry (no artefact, or the pair is missing from it). */
export const HEURISTIC_SAME_PLATFORM = { minM: 10, factor: 1, downM: 0, upM: 0 } as const;
export const HEURISTIC_RAIL_RAIL = { minM: 150, factor: 1.5, downM: 6, upM: 6 } as const;
export const HEURISTIC_OTHER = { minM: 200, factor: 1.5, downM: 8, upM: 8 } as const;

/** Shown on every personal estimate (decision M6: v1 has no vehicle position). */
export const BEST_DOOR_ASSUMPTION =
  "assumes you are at the best door (the train's position along the platform is unknown)";
export const HEURISTIC_ASSUMPTION = 'estimated geometry: no station map for this platform pair';
export const LIFT_ASSUMPTION = 'uses a lift: no path with stairs or escalators exists';
export const GATES_ASSUMPTION = `includes ${GATE_S} s to check out and in at the ticket gates (train ↔ metro)`;
