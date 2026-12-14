/**
 * `OutcomeLog` over the server's outcome API (decisions D16, D19): the signed-in account's
 * outcomes. List, log, set the seconds to spare, undo, export and import. The server validates every record against the
 * `OutcomeRecord` contract; a record it refuses comes back as a 422 naming the failing fields.
 *
 * The list comes a page at a time (`?offset=&limit=`, at most `OUTCOME_LIMITS.listPage`
 * outcomes, newest first); a full page says older outcomes may follow. The query holds two
 * numbers, nothing about a journey.
 *
 * An outcome id is the only journey-related value that appears in a URL (`PATCH`/`DELETE
 * /api/outcomes/{id}`); it is a random id and must match the server's id pattern, which this
 * module checks before sending.
 *
 * What the server learned from the log comes from `GET /api/calibration`, and its setting is
 * changed with `PUT /api/calibration/settings`.
 */
import {
  OUTCOME_LIMITS,
  type CalibrationSettings,
  type CalibrationView,
  type ImportResult,
  type OutcomeExport,
  type StoredOutcome,
} from '@sprinter/contracts';
import type { OutcomeLog } from './api.ts';
import { ApiFailure, IMPORT_TIMEOUT_MS, type Http } from './http.ts';
import { badResponse, isObject } from './remote-engine.ts';
import { t } from '../i18n/index.ts';

const OUTCOME_ID = new RegExp(OUTCOME_LIMITS.idPattern);

function isStored(v: unknown): v is StoredOutcome {
  return (
    isObject(v) &&
    isObject(v['record']) &&
    typeof v['record']['id'] === 'string' &&
    typeof v['record']['at'] === 'number' &&
    typeof v['record']['outcome'] === 'string' &&
    isObject(v['record']['transfer']) &&
    isObject(v['record']['predicted']) &&
    (v['display'] === null || isObject(v['display']))
  );
}

function checkStored(v: unknown): StoredOutcome {
  if (!isStored(v)) {
    throw badResponse();
  }
  return v;
}

function isSettings(v: unknown): v is CalibrationSettings {
  return (
    isObject(v) &&
    typeof v['enabled'] === 'boolean' &&
    (v['learnFrom'] === null || typeof v['learnFrom'] === 'number')
  );
}

function isSpeed(v: unknown): boolean {
  return isObject(v) && typeof v['factor'] === 'number' && typeof v['outcomes'] === 'number';
}

function isCalibration(v: unknown): v is CalibrationView {
  return (
    isObject(v) &&
    isSettings(v['settings']) &&
    typeof v['inUse'] === 'boolean' &&
    typeof v['outcomesUsed'] === 'number' &&
    isSpeed(v['overall']) &&
    Array.isArray(v['profiles']) &&
    v['profiles'].every(isSpeed) &&
    Array.isArray(v['stations']) &&
    v['stations'].every(
      (s) => isObject(s) && typeof s['complexId'] === 'string' && Array.isArray(s['pairs']),
    )
  );
}

const goneText = (): string => t('history.gone');

function itemPath(id: string): string {
  if (!OUTCOME_ID.test(id)) {
    throw new ApiFailure('not-found', goneText);
  }
  return `/api/outcomes/${encodeURIComponent(id)}`;
}

/** A 404 for one outcome, in the outcome's words. */
async function forItem<T>(call: () => Promise<T>): Promise<T> {
  try {
    return await call();
  } catch (e) {
    if (e instanceof ApiFailure && e.kind === 'not-found') {
      throw new ApiFailure('not-found', goneText, e.status, e.code);
    }
    throw e;
  }
}

export function createRemoteOutcomes(http: Http): OutcomeLog {
  return {
    async list(offset) {
      const page = OUTCOME_LIMITS.listPage;
      const from = Math.max(0, Math.trunc(offset));
      const v = await http.call('GET', `/api/outcomes?offset=${from}&limit=${page}`);
      if (!Array.isArray(v) || !v.every(isStored)) {
        throw badResponse();
      }
      return { items: v, more: v.length === page };
    },
    add: async (outcome) =>
      checkStored(await http.call('POST', '/api/outcomes', { json: outcome })),
    setSpare: async (id, spareS) =>
      checkStored(
        await forItem(() => http.call('PATCH', itemPath(id), { json: { spare_s: spareS } })),
      ),
    async remove(id) {
      await forItem(() => http.call('DELETE', itemPath(id)));
    },
    async exportAll() {
      const v = await http.call('GET', '/api/outcomes/export');
      if (!isObject(v) || !Array.isArray(v['records'])) {
        throw badResponse();
      }
      return v as unknown as OutcomeExport;
    },
    async importFile(json) {
      const v = await http.call('POST', '/api/outcomes/import', {
        text: json,
        timeoutMs: IMPORT_TIMEOUT_MS,
      });
      if (!isObject(v) || typeof v['added'] !== 'number' || typeof v['skipped'] !== 'number') {
        throw badResponse();
      }
      return v as unknown as ImportResult;
    },
    async calibration() {
      const v = await http.call('GET', '/api/calibration');
      if (!isCalibration(v)) {
        throw badResponse();
      }
      return v;
    },
    async setCalibrationSettings(settings) {
      const v = await http.call('PUT', '/api/calibration/settings', { json: settings });
      if (!isSettings(v)) {
        throw badResponse();
      }
      return v;
    },
  };
}
