// @vitest-environment node
import type { StoredOutcome } from '@sprinter/contracts';
import { describe, expect, it, vi } from 'vitest';
import { LEARNED_CALIBRATION } from '../test/server.ts';
import { ApiFailure, createHttp } from './http.ts';
import { createRemoteOutcomes } from './remote-outcomes.ts';

const STORED: StoredOutcome = {
  record: {
    id: '0b6f3c1e-1f7e-4d1c-9a63-2f9f3a7d5c11',
    at: 1_797_231_300,
    transfer: {
      complex_id: 'stoparea:17894',
      from_platform_id: '2993768',
      to_platform_id: '2993758',
      inbound_trip_id: '399185453@20261214',
      onward_trip_id: '404002614@20261214',
      service_date: '20261214',
    },
    profile_id: 'running',
    predicted: { needed_s: 59, available_s: 120, breakdown: { alight: 8 } },
    outcome: 'just',
    spare_s: null,
  },
  display: {
    station: 'Rotterdam Centraal',
    fromPlatform: 'platform 6',
    toPlatform: 'platform 14',
    inbound: 'Sprinter 5019',
    onward: 'Intercity 28531',
  },
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function logWith(replies: Response[]) {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetchMock = vi.fn((url: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(url), init: init ?? {} });
    return Promise.resolve((replies.length > 1 ? replies.shift()! : replies[0]!).clone());
  });
  const http = createHttp({
    fetch: fetchMock as unknown as typeof fetch,
    online: () => true,
  });
  return { log: createRemoteOutcomes(http), calls, fetchMock };
}

describe('remote outcome log', () => {
  it('lists, logs, sets seconds and undoes through /api/outcomes', async () => {
    const updated = { ...STORED, record: { ...STORED.record, spare_s: 4 } };
    const { log, calls } = logWith([
      json([STORED]),
      json(STORED, 201),
      json(updated),
      new Response(null, { status: 204 }),
    ]);
    expect(await log.list(0)).toEqual({ items: [STORED], more: false });
    expect(await log.add(STORED)).toEqual(STORED);
    expect(await log.setSpare(STORED.record.id, 4)).toEqual(updated);
    await log.remove(STORED.record.id);
    const id = STORED.record.id;
    expect(calls.map((c) => [c.init.method, c.url])).toEqual([
      ['GET', '/api/outcomes?offset=0&limit=500'],
      ['POST', '/api/outcomes'],
      ['PATCH', `/api/outcomes/${id}`],
      ['DELETE', `/api/outcomes/${id}`],
    ]);
    expect(JSON.parse(calls[1]!.init.body as string)).toEqual(STORED);
    expect(JSON.parse(calls[2]!.init.body as string)).toEqual({ spare_s: 4 });
    for (const { init } of calls) {
      expect(new Headers(init.headers).get('Authorization')).toBeNull();
    }
    // Every state-changing request declares JSON, a DELETE without a body too (else 415).
    const types = calls.map((c) => new Headers(c.init.headers).get('Content-Type'));
    expect(types).toEqual([null, 'application/json', 'application/json', 'application/json']);
    expect(calls[3]!.init.body).toBeUndefined();
  });

  it('lists a page at a time; a full page says older outcomes may follow', async () => {
    const full = Array.from({ length: 500 }, (_, i) => ({
      ...STORED,
      record: { ...STORED.record, id: `o${i}` },
    }));
    const { log, calls } = logWith([json(full), json([STORED])]);
    expect((await log.list(0)).more).toBe(true);
    expect(await log.list(500)).toEqual({ items: [STORED], more: false });
    expect(calls.map((c) => c.url)).toEqual([
      '/api/outcomes?offset=0&limit=500',
      '/api/outcomes?offset=500&limit=500',
    ]);
  });

  it('404 for an id the server does not have', async () => {
    const { log } = logWith([json({ detail: 'no outcome with this id', code: 'not-found' }, 404)]);
    await expect(log.setSpare('gone', 3)).rejects.toMatchObject({
      kind: 'not-found',
      message: 'This outcome is no longer on your Sprinter server.',
    });
    await expect(log.remove('gone')).rejects.toMatchObject({ kind: 'not-found' });
  });

  it('never puts anything but a valid id in a URL', async () => {
    const { log, fetchMock } = logWith([json(STORED)]);
    await expect(log.setSpare('../status', 3)).rejects.toBeInstanceOf(ApiFailure);
    await expect(log.remove('a b')).rejects.toMatchObject({ kind: 'not-found' });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('409 when the log is full', async () => {
    const { log } = logWith([
      json({ detail: 'the outcome log is full', code: 'outcome-log-full' }, 409),
    ]);
    await expect(log.add(STORED)).rejects.toMatchObject({
      kind: 'log-full',
      message: 'The outcome log on your server is full (20,000 records).',
    });
  });

  it("422: the server's refusal, by field name", async () => {
    const { log } = logWith([
      json({ detail: 'invalid request', code: 'invalid-request', fields: ['body.record.id'] }, 422),
    ]);
    await expect(log.add(STORED)).rejects.toMatchObject({
      kind: 'invalid',
      message: 'Your Sprinter server refused the request: invalid request (body.record.id).',
    });
  });

  it('exports and imports through the server; an import file is sent as it is', async () => {
    const file = { format_version: 1, exported_at: 1, app_version: 'x', records: [] };
    const text = `${JSON.stringify(file)}\n`;
    const { log, calls } = logWith([json(file), json({ added: 2, skipped: 1 })]);
    expect(await log.exportAll()).toEqual(file);
    expect(await log.importFile(text)).toEqual({ added: 2, skipped: 1 });
    expect(calls.map((c) => [c.init.method, c.url])).toEqual([
      ['GET', '/api/outcomes/export'],
      ['POST', '/api/outcomes/import'],
    ]);
    expect(calls[1]!.init.body).toBe(text);
    expect(new Headers(calls[1]!.init.headers).get('Content-Type')).toBe('application/json');
  });

  it('reads what the server learned and changes its setting', async () => {
    const settings = { enabled: false, learnFrom: 1_797_231_000 };
    const { log, calls } = logWith([json(LEARNED_CALIBRATION), json(settings)]);
    expect(await log.calibration()).toEqual(LEARNED_CALIBRATION);
    expect(await log.setCalibrationSettings(settings)).toEqual(settings);
    expect(calls.map((c) => [c.init.method, c.url])).toEqual([
      ['GET', '/api/calibration'],
      ['PUT', '/api/calibration/settings'],
    ]);
    expect(JSON.parse(calls[1]!.init.body as string)).toEqual(settings);
  });

  it('refuses a calibration answer of the wrong shape', async () => {
    const { log } = logWith([
      json({ ...LEARNED_CALIBRATION, stations: [{ pairs: [] }] }),
      json({ ...LEARNED_CALIBRATION, settings: { enabled: 'yes', learnFrom: null } }),
      json({ ...LEARNED_CALIBRATION, profiles: [{ factor: '1' }] }),
      json({ enabled: true }),
    ]);
    await expect(log.calibration()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(log.calibration()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(log.calibration()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(
      log.setCalibrationSettings({ enabled: true, learnFrom: null }),
    ).rejects.toMatchObject({ kind: 'bad-response' });
  });

  it('refuses answers of the wrong shape', async () => {
    const { log } = logWith([json([{ record: 1 }]), json({ records: 1 }), json({ added: 'x' })]);
    await expect(log.list(0)).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(log.exportAll()).rejects.toMatchObject({ kind: 'bad-response' });
    await expect(log.importFile('{}')).rejects.toMatchObject({ kind: 'bad-response' });
  });
});
