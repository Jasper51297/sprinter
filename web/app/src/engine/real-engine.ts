/**
 * Adapter from the real engine contract (`Engine` in @sprinter/engine) to the app's AppEngine.
 *
 * This is where the real engine plugs in. Given a decoded snapshot, an engine created by the
 * engine package's factory, and the transfer models that factory was given, it answers the same
 * questions as the FakeEngine. See select-engine.ts for how it gets switched on.
 */
import type {
  Engine,
  Query,
  TimetableSnapshot,
  TransferEstimate,
  TransferModels,
} from '@sprinter/engine';
import type { AppEngine, DataStatus, ReestimateRequest, SearchView } from './api.ts';
import { buildLookup, stationOptions } from './lookup.ts';

export interface RealEngineDeps {
  readonly snapshot: TimetableSnapshot;
  readonly engine: Engine;
  readonly transferModels: TransferModels;
  readonly status: DataStatus;
}

export function createRealAppEngine(deps: RealEngineDeps): AppEngine {
  const { snapshot, engine, transferModels, status } = deps;
  const stations = stationOptions(snapshot);
  return {
    status: () => Promise.resolve(status),
    stations: () => Promise.resolve(stations),
    search: (query: Query): Promise<SearchView> => {
      const result = engine.search(query);
      return Promise.resolve({ query, result, lookup: buildLookup(snapshot, result) });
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
