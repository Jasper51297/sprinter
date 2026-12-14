/**
 * `AppEngine` over the server's API: status, station options, search and re-estimate.
 *
 * Each answer's shape is checked before the screens see it (the fields they rely on exist and
 * have the right JSON type); an answer that fails the check is an `ApiFailure` of kind
 * `bad-response`. The server validates every request against the same contracts, so a request
 * the screens build wrongly comes back as a 422 with the failing field names.
 */
import type {
  ReestimateRequest,
  SearchRequest,
  SearchView,
  StationOption,
  StatusView,
  TransferEstimate,
} from '@sprinter/contracts';
import type { AppEngine } from './api.ts';
import { t } from '../i18n/index.ts';
import { ApiFailure, PLANNING_TIMEOUT_MS, type Http } from './http.ts';

export const isObject = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

export function badResponse(): ApiFailure {
  return new ApiFailure('bad-response', () => t('error.badResponse'));
}

function isRealtime(v: unknown): boolean {
  if (!isObject(v)) {
    return false;
  }
  return v['kind'] === 'live'
    ? typeof v['asOf'] === 'number' && typeof v['ageS'] === 'number'
    : v['kind'] === 'planned' && typeof v['reason'] === 'string';
}

const isDataset = (v: unknown): boolean => isObject(v) && typeof v['source'] === 'string';

export function checkStatus(v: unknown): StatusView {
  if (
    !isObject(v) ||
    typeof v['snapshotId'] !== 'string' ||
    !isObject(v['timetable']) ||
    !Array.isArray(v['timetable']['serviceDates']) ||
    !isDataset(v['timetable']) ||
    !isDataset(v['stations']) ||
    !isDataset(v['delays']) ||
    !isObject(v['doorCloseLeadS']) ||
    !Array.isArray(v['attribution']) ||
    typeof v['engineState'] !== 'string' ||
    !isRealtime(v['realtime'])
  ) {
    throw badResponse();
  }
  return v as unknown as StatusView;
}

export function checkStations(v: unknown): StationOption[] {
  if (
    !Array.isArray(v) ||
    !v.every(
      (s) =>
        isObject(s) &&
        typeof s['id'] === 'string' &&
        typeof s['name'] === 'string' &&
        (s['code'] === null || typeof s['code'] === 'string'),
    )
  ) {
    throw badResponse();
  }
  return v as StationOption[];
}

export function checkSearchView(v: unknown): SearchView {
  if (
    !isObject(v) ||
    typeof v['snapshotId'] !== 'string' ||
    !isObject(v['query']) ||
    typeof v['query']['from'] !== 'string' ||
    typeof v['query']['to'] !== 'string' ||
    typeof v['query']['departAfter'] !== 'number' ||
    !isObject(v['query']['profile']) ||
    !isObject(v['result']) ||
    !Array.isArray(v['result']['baseline']) ||
    !Array.isArray(v['result']['aggressive']) ||
    !isObject(v['lookup']) ||
    !isObject(v['lookup']['complexes']) ||
    !isObject(v['lookup']['platforms']) ||
    !isObject(v['lookup']['trips']) ||
    !isRealtime(v['realtime'])
  ) {
    throw badResponse();
  }
  return v as unknown as SearchView;
}

function checkEstimate(v: unknown): TransferEstimate | null {
  if (v === null) {
    return null;
  }
  if (!isObject(v) || typeof v['seconds'] !== 'number' || !isObject(v['breakdown'])) {
    throw badResponse();
  }
  return v as unknown as TransferEstimate;
}

export function createRemoteEngine(http: Http): AppEngine {
  return {
    status: async () => checkStatus(await http.call('GET', '/api/status')),
    stations: async () => checkStations(await http.call('GET', '/api/station-options')),
    search: async (request: SearchRequest) =>
      checkSearchView(
        await http.call('POST', '/api/search', { json: request, timeoutMs: PLANNING_TIMEOUT_MS }),
      ),
    reestimate: async (request: ReestimateRequest) =>
      checkEstimate(
        await http.call('POST', '/api/reestimate', {
          json: request,
          timeoutMs: PLANNING_TIMEOUT_MS,
        }),
      ),
  };
}
