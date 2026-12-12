/**
 * `OutcomeLog` over the server's outcome API (decision D16): list, log, set the seconds to
 * spare, undo, export and import. The server validates every record against the
 * `OutcomeRecord` contract; a record it refuses comes back as a 422 naming the failing fields.
 *
 * An outcome id is the only journey-related value that appears in a URL (`PATCH`/`DELETE
 * /api/outcomes/{id}`); it is a random id and must match the server's id pattern, which this
 * module checks before sending.
 */
import {
  OUTCOME_LIMITS,
  type ImportResult,
  type OutcomeExport,
  type StoredOutcome,
} from '@sprinter/contracts';
import type { OutcomeLog } from './api.ts';
import { ApiFailure, IMPORT_TIMEOUT_MS, type Http } from './http.ts';
import { badResponse, isObject } from './remote-engine.ts';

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

function itemPath(id: string): string {
  if (!OUTCOME_ID.test(id)) {
    throw new ApiFailure('not-found', 'This outcome is no longer on your Sprinter server.');
  }
  return `/api/outcomes/${encodeURIComponent(id)}`;
}

export function createRemoteOutcomes(http: Http): OutcomeLog {
  return {
    async list() {
      const v = await http.call('GET', '/api/outcomes');
      if (!Array.isArray(v) || !v.every(isStored)) {
        throw badResponse();
      }
      return v;
    },
    add: async (outcome) =>
      checkStored(await http.call('POST', '/api/outcomes', { json: outcome })),
    setSpare: async (id, spareS) =>
      checkStored(await http.call('PATCH', itemPath(id), { json: { spare_s: spareS } })),
    async remove(id) {
      await http.call('DELETE', itemPath(id));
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
  };
}
