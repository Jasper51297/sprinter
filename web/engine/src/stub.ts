/**
 * Placeholder engine until the real McRAPTOR engine lands (Phase 3).
 *
 * It answers every question with "not implemented" instead of a plausible-looking empty result,
 * so the verification harness can report PENDING honestly: a negative case does not "pass"
 * merely because a stub offered nothing.
 */
import type { EngineFactory, RiskModel, TransferModels } from './contracts.ts';

/** False until a real engine replaces the stub. The harness reads this. */
export const ENGINE_IMPLEMENTED = false;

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
