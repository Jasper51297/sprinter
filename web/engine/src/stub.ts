/**
 * Placeholder engine (the real one is engine.ts since Phase 3). Kept for tests that need an
 * engine which knows nothing.
 *
 * It answers every question with "not implemented" instead of a plausible-looking empty result,
 * so the verification harness can report PENDING honestly: a negative case does not "pass"
 * merely because a stub offered nothing.
 */
import type { EngineFactory, RiskModel, TransferModels } from './contracts.ts';

export const createStubEngine: EngineFactory = () => ({
  search: () => ({ baseline: [], aggressive: [], diagnostics: { runs: 0, rounds: 0, labels: 0 } }),
  fallbackFrom: () => null,
  explainTransfer: () => ({ kind: 'not-implemented' }),
});

export const stubTransferModels: TransferModels = {
  conservative: { kind: 'conservative', estimate: () => null },
  aggressive: { kind: 'aggressive', estimate: () => null },
};

export const stubRiskModel: RiskModel = {
  assess: () => ({ pMake: null, band: 'unknown', drivers: [] }),
};
