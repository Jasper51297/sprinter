/**
 * Adapter from the real engine contract (`Engine` in @sprinter/engine) to the app's AppEngine.
 *
 * This is where the real engine plugs in. Given a decoded snapshot, an engine created by the
 * engine package's factory, and the transfer models that factory was given, it answers the same
 * questions as the FakeEngine. See select-engine.ts for how it gets switched on.
 *
 * Realtime: given the current time, each search asks the overlay source (data/overlay.ts) for
 * the overlay to use and passes it to `engine.search`, which applies it to both passes and to
 * every fallback of that search. Without a usable overlay the search runs on planned times,
 * and the view says why (`SearchView.realtime`).
 */
import type {
  Engine,
  Query,
  SearchResult,
  TimetableSnapshot,
  TransferEstimate,
  TransferModels,
} from '@sprinter/engine';
import type { OverlayPick, OverlaySource } from '../data/overlay.ts';
import type {
  AppEngine,
  DataStatus,
  RealtimeStatus,
  ReestimateRequest,
  SearchOptions,
  SearchView,
} from './api.ts';
import { buildLookup, stationOptions } from './lookup.ts';

export interface RealEngineDeps {
  readonly snapshot: TimetableSnapshot;
  readonly engine: Engine;
  readonly transferModels: TransferModels;
  readonly status: DataStatus;
  /** Where realtime overlays come from; without it every search uses planned times. */
  readonly overlays?: OverlaySource;
}

const NOT_REQUESTED: OverlayPick = {
  overlay: null,
  status: { kind: 'planned', reason: 'not-requested' },
};

export function createRealAppEngine(deps: RealEngineDeps): AppEngine {
  const { snapshot, engine, transferModels, status, overlays } = deps;
  const stations = stationOptions(snapshot);
  return {
    status: () => Promise.resolve(status),
    stations: () => Promise.resolve(stations),
    search: async (query: Query, options?: SearchOptions): Promise<SearchView> => {
      const now = options?.now;
      const pick =
        now === undefined || overlays === undefined ? NOT_REQUESTED : await overlays.current(now);
      let realtime: RealtimeStatus = pick.status;
      let result: SearchResult;
      if (pick.overlay === null) {
        result = engine.search(query);
      } else {
        try {
          result = engine.search(query, pick.overlay);
        } catch {
          // Never fail a search because of live data: plan again without it. A problem with
          // the query itself throws again here and reaches the caller as before.
          result = engine.search(query);
          realtime = { kind: 'planned', reason: 'unavailable' };
        }
      }
      return { query, result, lookup: buildLookup(snapshot, result), realtime };
    },
    reestimate: (req: ReestimateRequest): Promise<TransferEstimate | null> => {
      const toPlatformIdx = snapshot.platforms.findIndex(
        (p) =>
          p.complexIdx === req.complexIdx &&
          p.code !== null &&
          p.code.toLowerCase() === req.toPlatformCode.toLowerCase(),
      );
      if (toPlatformIdx === -1) {
        return Promise.resolve(null);
      }
      return Promise.resolve(
        transferModels.aggressive.estimate({
          complexIdx: req.complexIdx,
          fromPlatformIdx: req.fromPlatformIdx,
          toPlatformIdx,
          profile: req.profile,
          at: req.at,
          inboundTripIdx: req.inboundTripIdx,
          onwardTripIdx: req.onwardTripIdx,
        }),
      );
    },
  };
}
