import { describe, expect, it } from 'vitest';
import { network } from './testing/dsl.ts';
import { DEFAULT_PROFILES } from './profiles.ts';
import { createStubEngine, ENGINE_IMPLEMENTED, stubRiskModel, stubTransferModels } from './stub.ts';

describe('stub engine', () => {
  const { snapshot } = network()
    .station('a', 'A', ['1'])
    .station('b', 'B', ['1'])
    .trip('X 1', [
      ['a', '1', '10:00'],
      ['b', '1', '10:10'],
    ])
    .build();
  const engine = createStubEngine(snapshot, stubTransferModels, stubRiskModel);
  const query = {
    from: 'stoparea:a',
    to: 'stoparea:b',
    departAfter: 0,
    windowS: 3600,
    profile: DEFAULT_PROFILES.running,
    maxTransfers: 4,
  };

  it('says it is not implemented rather than pretending', () => {
    expect(ENGINE_IMPLEMENTED).toBe(false);
    expect(
      engine.explainTransfer(query, { complexId: 'x', arriveTripId: 'y', departTripId: 'z' }),
    ).toEqual({ kind: 'not-implemented' });
    expect(engine.search(query).aggressive).toEqual([]);
    expect(engine.fallbackFrom({ complexId: 'a', platformId: 'a-1', time: 0 }, 'b', [])).toBeNull();
  });

  it('has stub models that never invent a transfer time or a probability', () => {
    expect(stubTransferModels.aggressive.estimate({} as never)).toBeNull();
    expect(stubTransferModels.conservative.estimate({} as never)).toBeNull();
    expect(stubRiskModel.assess({} as never)).toMatchObject({ pMake: null, band: 'unknown' });
  });
});
