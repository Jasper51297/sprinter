/**
 * Candidate walking paths per platform pair, and the fastest one for a profile.
 *
 * Paths come from the station artefact when it covers the pair, otherwise from the heuristic
 * (geometry.ts). Paths that need a lift are only kept when no path without a lift exists
 * (`liftPolicy: 'only-if-no-alternative'`, decision M4).
 */
import type { PathFeatures, PlatformPair, StationArtefact } from '@sprinter/contracts';
import type { MobilityProfile, TimetableSnapshot } from '../contracts.ts';
import {
  ESCALATOR_BELT_MPS,
  ESCALATOR_ENTRY_S,
  HEURISTIC_ON_PLATFORM_M,
  LIFT_COST_S,
} from './constants.ts';
import { heuristicPath } from './geometry.ts';
import { validateProfile } from './validate.ts';

export interface PairGeometry {
  readonly complexIdx: number;
  /** Candidate paths after the lift policy; never empty. */
  readonly paths: readonly PathFeatures[];
  /** Door → access point on A plus access point → door on B (v1 "best door"). */
  readonly onPlatformM: number;
  /** False when the heuristic stood in for a missing artefact or pair. */
  readonly mapped: boolean;
}

export interface SelectedPath {
  readonly pair: PairGeometry;
  readonly path: PathFeatures;
  readonly onPlatformS: number;
  readonly horizontalS: number;
  readonly verticalS: number;
}

/** Time to cover `metres` at `speed`; zero distance takes zero time even at zero speed. */
function secondsFor(metres: number, speed: number): number {
  return metres === 0 ? 0 : metres / speed;
}

/** pathTime(P) of docs/transfer-model.md, split into horizontal and vertical seconds. */
export function pathTimes(
  path: PathFeatures,
  profile: MobilityProfile,
): { readonly horizontalS: number; readonly verticalS: number } {
  const ownEscalatorSpeed =
    profile.escalator.mode === 'stand' ? 0 : profile.escalator.addedSpeedMps;
  let verticalS =
    secondsFor(path.stairs_up_rise_m, profile.stairUpMps) +
    secondsFor(path.stairs_down_rise_m, profile.stairDownMps) +
    path.lifts * LIFT_COST_S;
  for (const escalator of path.escalators) {
    verticalS += ESCALATOR_ENTRY_S + escalator.length_m / (ESCALATOR_BELT_MPS + ownEscalatorSpeed);
  }
  return { horizontalS: secondsFor(path.horizontal_m, profile.flatPaceMps), verticalS };
}

export class PathCatalog {
  private readonly pairs = new Map<number, PairGeometry | null>();
  private readonly artefactPairs = new Map<string, ReadonlyMap<string, PlatformPair>>();
  private readonly selections = new WeakMap<MobilityProfile, Map<number, SelectedPath | null>>();
  private lastProfile: MobilityProfile | undefined;
  private lastCache: Map<number, SelectedPath | null> | undefined;

  private readonly snapshot: TimetableSnapshot;
  private readonly stations: ReadonlyMap<string, StationArtefact>;

  constructor(snapshot: TimetableSnapshot, stations: ReadonlyMap<string, StationArtefact>) {
    this.snapshot = snapshot;
    this.stations = stations;
  }

  /** Geometry of a platform pair, or null when the platforms are not in one complex. */
  pair(fromIdx: number, toIdx: number): PairGeometry | null {
    const key = fromIdx * this.snapshot.platforms.length + toIdx;
    let geometry = this.pairs.get(key);
    if (geometry === undefined) {
      geometry = this.build(fromIdx, toIdx);
      this.pairs.set(key, geometry);
    }
    return geometry;
  }

  /** The fastest candidate path for this profile (cached per profile object). */
  select(fromIdx: number, toIdx: number, profile: MobilityProfile): SelectedPath | null {
    // One search uses one profile: remember its cache to skip the WeakMap on the hot path.
    let cache = profile === this.lastProfile ? this.lastCache : this.selections.get(profile);
    if (cache === undefined) {
      validateProfile(profile);
      cache = new Map();
      this.selections.set(profile, cache);
    }
    this.lastProfile = profile;
    this.lastCache = cache;
    const key = fromIdx * this.snapshot.platforms.length + toIdx;
    let selected = cache.get(key);
    if (selected === undefined) {
      const pair = this.pair(fromIdx, toIdx);
      selected = pair === null ? null : fastest(pair, profile);
      cache.set(key, selected);
    }
    return selected;
  }

  private build(fromIdx: number, toIdx: number): PairGeometry | null {
    const from = this.snapshot.platforms[fromIdx];
    const to = this.snapshot.platforms[toIdx];
    if (from === undefined || to === undefined || from.complexIdx !== to.complexIdx) {
      return null;
    }
    const complexId = (this.snapshot.complexes[from.complexIdx] as { id: string }).id;
    const artefact = this.stations.get(complexId);
    const onPlatformM = artefact?.on_platform_default_m ?? HEURISTIC_ON_PLATFORM_M;
    const mapped = artefact === undefined ? undefined : this.artefactPair(artefact, from.id, to.id);
    if (mapped === undefined) {
      const path = heuristicPath(fromIdx, toIdx, from, to);
      return { complexIdx: from.complexIdx, paths: [path], onPlatformM, mapped: false };
    }
    const withoutLift = mapped.paths.filter((p) => p.lifts === 0);
    return {
      complexIdx: from.complexIdx,
      paths: withoutLift.length > 0 ? withoutLift : mapped.paths,
      onPlatformM,
      mapped: true,
    };
  }

  private artefactPair(
    artefact: StationArtefact,
    from: string,
    to: string,
  ): PlatformPair | undefined {
    let index = this.artefactPairs.get(artefact.complex_id);
    if (index === undefined) {
      index = new Map(artefact.pairs.map((p) => [`${p.from_platform_id}|${p.to_platform_id}`, p]));
      this.artefactPairs.set(artefact.complex_id, index);
    }
    return index.get(`${from}|${to}`);
  }
}

function fastest(pair: PairGeometry, profile: MobilityProfile): SelectedPath {
  const onPlatformS = secondsFor(pair.onPlatformM, profile.flatPaceMps);
  let best: SelectedPath | null = null;
  for (const path of pair.paths) {
    const { horizontalS, verticalS } = pathTimes(path, profile);
    if (best === null || horizontalS + verticalS < best.horizontalS + best.verticalS) {
      best = { pair, path, onPlatformS, horizontalS, verticalS };
    }
  }
  return best as SelectedPath;
}
