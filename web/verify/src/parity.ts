/**
 * `make engine-parity`, TypeScript side (decision D15): runs this engine over a query corpus and
 * writes its answers as JSON. The Python port (`sprinter_data.parity`) answers the same corpus
 * and compares. Both read the same Arrow snapshot.
 *
 *   node verify/src/parity.ts --snapshot DIR --corpus FILE --out FILE
 *                             [--stations DIR] [--delay-model FILE]
 *
 * The corpus is a list of groups; each group has an optional calibration and realtime overlay
 * and a list of items (transfer estimates, risk, searches, explanations, fallbacks).
 */
import { readFile, writeFile } from 'node:fs/promises';
import { parseArgs } from 'node:util';
import type { RealtimeOverlay } from '@sprinter/contracts';
import {
  createEngine,
  createRiskModel,
  createTransferModels,
  type CalibrationState,
  type ExpectedTransfer,
  type MobilityProfile,
  type Query,
  type TransferContext,
} from '@sprinter/engine';
import { loadDelayModel, loadSnapshotDir, loadStationArtefacts } from './load.ts';

interface CtxJson extends Omit<TransferContext, 'profile'> {
  readonly profile: MobilityProfile;
}

type Item =
  | { readonly kind: 'estimate'; readonly ctx: CtxJson; readonly availableS: number }
  | {
      readonly kind: 'risk';
      readonly ctx: CtxJson;
      readonly slackS: number;
      readonly live?: { readonly inboundDelayS: number; readonly ageS: number };
      readonly platformConfirmed?: boolean;
      readonly withPair: boolean;
    }
  | { readonly kind: 'search'; readonly query: Query }
  | { readonly kind: 'explain'; readonly query: Query; readonly expected: ExpectedTransfer }
  | {
      readonly kind: 'fallbackFrom';
      readonly from: {
        readonly complexId: string;
        readonly platformId: string;
        readonly time: number;
      };
      readonly to: string;
      readonly exclude: readonly string[];
    };

interface Group {
  readonly calibration?: CalibrationState;
  readonly overlay?: RealtimeOverlay;
  readonly items: readonly Item[];
}

const { values } = parseArgs({
  options: {
    snapshot: { type: 'string' },
    corpus: { type: 'string' },
    out: { type: 'string' },
    stations: { type: 'string' },
    'delay-model': { type: 'string' },
  },
});
if (values.snapshot === undefined || values.corpus === undefined || values.out === undefined) {
  console.error('usage: parity.ts --snapshot DIR --corpus FILE --out FILE [--stations DIR]');
  process.exit(2);
}

const snapshot = await loadSnapshotDir(values.snapshot);
const stations =
  values.stations === undefined ? new Map() : await loadStationArtefacts(values.stations);
const delayModel =
  values['delay-model'] === undefined ? undefined : await loadDelayModel(values['delay-model']);
const corpus = JSON.parse(await readFile(values.corpus, 'utf8')) as {
  readonly groups: readonly Group[];
};

/** One profile object per distinct JSON, as a caller would keep its profile. */
const profiles = new Map<string, MobilityProfile>();
const profileOf = (p: MobilityProfile): MobilityProfile => {
  const key = JSON.stringify(p);
  let profile = profiles.get(key);
  if (profile === undefined) {
    profile = { ...p, escalator: { ...p.escalator } };
    profiles.set(key, profile);
  }
  return profile;
};
const ctxOf = (c: CtxJson): TransferContext => ({ ...c, profile: profileOf(c.profile) });
const queryOf = (q: Query): Query => ({ ...q, profile: profileOf(q.profile) });

const results: unknown[][] = [];
for (const group of corpus.groups) {
  const models = createTransferModels(snapshot, stations, group.calibration);
  const risk = createRiskModel(snapshot, delayModel, group.calibration);
  const engine = createEngine(snapshot, models, risk);
  const out: unknown[] = [];
  for (const item of group.items) {
    switch (item.kind) {
      case 'estimate': {
        const ctx = ctxOf(item.ctx);
        out.push({
          personal: models.aggressive.estimate(ctx),
          personalSeconds: models.aggressive.neededSeconds(ctx),
          conservative: models.conservative.estimate(ctx),
          conservativeSeconds: models.conservative.neededSeconds(ctx),
          pace: models.aggressive.requiredPaceMps(ctx, item.availableS),
        });
        break;
      }
      case 'risk': {
        const ctx = ctxOf(item.ctx);
        const needed = models.aggressive.estimate(ctx) ?? models.conservative.estimate(ctx);
        out.push(
          needed === null
            ? null
            : risk.assess({
                slackS: item.slackS,
                needed,
                complexIdx: ctx.complexIdx,
                inboundTripIdx: ctx.inboundTripIdx,
                onwardTripIdx: ctx.onwardTripIdx,
                at: ctx.at,
                ...(item.live === undefined ? {} : { live: item.live }),
                ...(item.platformConfirmed === undefined
                  ? {}
                  : { platformConfirmed: item.platformConfirmed }),
                ...(item.withPair
                  ? { fromPlatformIdx: ctx.fromPlatformIdx, toPlatformIdx: ctx.toPlatformIdx }
                  : {}),
              }),
        );
        break;
      }
      case 'search':
        out.push(engine.search(queryOf(item.query), group.overlay));
        break;
      case 'explain':
        out.push(engine.explainTransfer(queryOf(item.query), item.expected, group.overlay));
        break;
      case 'fallbackFrom':
        out.push(engine.fallbackFrom(item.from, item.to, item.exclude, group.overlay));
        break;
    }
  }
  results.push(out);
}
await writeFile(values.out, JSON.stringify({ results }));
