// Pages, limits and a busy server: the History list a page at a time, what was learned while
// the server works it out, the passkey limit, reserved usernames, and the admin's view of
// sign-up and its bulk action.
import type { CalibrationView, StoredOutcome } from '@sprinter/contracts';
import { act, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  FIRST_WAIT_MS,
  MAX_TRIES,
  MAX_WAIT_MS,
  pendingWaitMs,
  useCalibrationView,
} from '../calibration-view.ts';
import type { OutcomeLog } from '../engine/api.ts';
import { ApiFailure } from '../engine/http.ts';
import { renderApp, SAMPLE_NOW } from '../test/helpers.tsx';
import { memoryAccounts, memoryOutcomes } from '../test/server.ts';

afterEach(() => {
  vi.useRealTimers();
});

function outcome(i: number): StoredOutcome {
  return {
    record: {
      id: `o${i}`,
      at: SAMPLE_NOW - i * 60,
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
      outcome: 'room',
      spare_s: i,
    },
    display: {
      station: 'Rotterdam Centraal',
      fromPlatform: 'platform 6',
      toPlatform: 'platform 14',
      inbound: 'Sprinter 5019',
      onward: 'Intercity 28531',
    },
  };
}

describe('History a page at a time', () => {
  it('says when older outcomes may follow, and shows them on request', async () => {
    const user = userEvent.setup();
    const outcomes = memoryOutcomes(Array.from({ length: 5 }, (_, i) => outcome(i)));
    outcomes.pageSize = 3;
    await renderApp({ outcomes, hash: '#/history' });
    const list = await screen.findByRole('list', { name: 'Your outcomes' });
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(3));
    expect(screen.getByText('Showing your newest 3 outcomes.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Show older outcomes' }));
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(5));
    // The last page was not full: nothing more to show.
    expect(screen.queryByRole('button', { name: 'Show older outcomes' })).toBeNull();
    expect(screen.getByText('Room to spare (4 s)')).toBeInTheDocument();
  });

  it('a full last page still offers more; an empty next page ends it', async () => {
    const user = userEvent.setup();
    const outcomes = memoryOutcomes(Array.from({ length: 4 }, (_, i) => outcome(i)));
    outcomes.pageSize = 2;
    await renderApp({ outcomes, hash: '#/history' });
    await user.click(await screen.findByRole('button', { name: 'Show older outcomes' }));
    await user.click(await screen.findByRole('button', { name: 'Show older outcomes' }));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Show older outcomes' })).toBeNull(),
    );
    expect(screen.getByText('Room to spare (3 s)')).toBeInTheDocument();
  });
});

describe('what was learned, while the server works it out', () => {
  it('waits at least the server’s Retry-After, doubling up to 30 s', () => {
    const pending = (retry: number | null) =>
      new ApiFailure('calibration-pending', 'x', 503, 'calibration-pending', retry);
    expect([0, 1, 2, 3, 4, 5].map((n) => pendingWaitMs(pending(null), n))).toEqual([
      FIRST_WAIT_MS,
      4_000,
      8_000,
      16_000,
      MAX_WAIT_MS,
      MAX_WAIT_MS,
    ]);
    expect(pendingWaitMs(pending(10), 0)).toBe(10_000);
  });

  it('says it is updating, asks again later, and shows the view', async () => {
    const outcomes = memoryOutcomes();
    outcomes.calibrationPending = 1;
    await renderApp({ outcomes, hash: '#/history' });
    expect(await screen.findByText(/still working out what it learned/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/Nothing learned yet/)).toBeInTheDocument(), {
      timeout: 4_000,
    });
    expect(outcomes.calibrationCalls).toHaveLength(2);
    const [first, second] = outcomes.calibrationCalls;
    expect((second ?? 0) - (first ?? 0)).toBeGreaterThanOrEqual(FIRST_WAIT_MS - 50);
  });

  it(`gives up after ${MAX_TRIES} pending answers, without hammering the server`, async () => {
    vi.useFakeTimers();
    const calibration = vi.fn(async (): Promise<CalibrationView> => {
      throw new ApiFailure('calibration-pending', 'x', 503, 'calibration-pending', 2);
    });
    const outcomes = { calibration } as unknown as OutcomeLog;
    const { result } = renderHook(() => useCalibrationView(outcomes, 0));
    // Asks at 0, 2, 6, 14, 30 and 60 s (waits 2, 4, 8, 16 and 30 s), then stops.
    await act(() => vi.advanceTimersByTimeAsync(7_000));
    expect(calibration).toHaveBeenCalledTimes(3);
    expect(result.current.pending).toBe(true);
    await act(() => vi.advanceTimersByTimeAsync(10 * 60_000));
    expect(calibration).toHaveBeenCalledTimes(MAX_TRIES);
    expect(result.current.pending).toBe(false);
    expect(result.current.error).toMatch(/Look again in a minute/);
    expect(result.current.view).toBeNull();
  });
});

describe('account limits', () => {
  it('at the passkey limit, the account screen offers no new passkey', async () => {
    const accounts = memoryAccounts();
    const first = accounts.passkeys[0];
    if (first === undefined) {
      throw new Error('no passkey');
    }
    accounts.passkeys = Array.from({ length: 10 }, (_, i) => ({
      ...first,
      id: `pkey${String(i).padStart(4, '0')}abcdefghijklmnop`,
      label: `Key ${i}`,
    }));
    await renderApp({ accounts, hash: '#/account' });
    expect(
      await screen.findByText(/An account holds at most 10 passkeys: remove one to add another/),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add a passkey' })).toBeNull();
    expect(screen.getByText(/at most 20 sessions/)).toBeInTheDocument();
  });

  it('a reserved username is refused before anything is sent', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ signedIn: false });
    await renderApp({ accounts, hash: '#/signup' });
    for (const name of ['support', 'Admin2', 'sprinterfan']) {
      const field = await screen.findByLabelText('Username');
      await user.clear(field);
      await user.type(field, name);
      await user.click(screen.getByRole('button', { name: 'Create account with a passkey' }));
      expect(screen.getByRole('alert')).toHaveTextContent('This username is not available');
    }
    expect(accounts.signUps).toEqual([]);
  });

  it('the privacy notice states how long audit entries are kept, from the server', async () => {
    const accounts = memoryAccounts({ signedIn: false });
    accounts.auth = { ...accounts.auth, auditDays: 90 };
    await renderApp({ accounts, hash: '#/privacy' });
    expect(await screen.findByText('Audit entries about your account: 90 days.')).toBeVisible();
  });
});

describe('the admin view of sign-up', () => {
  it('shows how close sign-up is to its caps, and when a cap last refused one', async () => {
    const accounts = memoryAccounts({ role: 'admin' });
    accounts.capsHit = { perDay: null, maxAccounts: SAMPLE_NOW - 3600 };
    await renderApp({ accounts, hash: '#/admin' });
    const view = await screen.findByLabelText('Sign-up so far');
    expect(view).toHaveTextContent('Accounts2 of at most 200');
    expect(view).toHaveTextContent('Daily cap last refused a sign-upnever');
    expect(view).toHaveTextContent('Account cap last refused a sign-up14 Dec 06:55');
  });

  it('disables the accounts without outcomes created in a range, after a question stating the count', async () => {
    const user = userEvent.setup();
    const accounts = memoryAccounts({ role: 'admin' });
    const [me, second] = accounts.accounts;
    if (me === undefined || second === undefined) {
      throw new Error('accounts');
    }
    accounts.accounts = [
      me,
      { ...second, outcomes: 0, createdAt: SAMPLE_NOW - 600 },
      {
        ...second,
        id: 'acct0003abcdefghijklmnop',
        username: 'third',
        outcomes: 0,
        createdAt: SAMPLE_NOW - 300,
      },
      {
        ...second,
        id: 'acct0004abcdefghijklmnop',
        username: 'busy',
        outcomes: 4,
        createdAt: SAMPLE_NOW - 200,
      },
    ];
    await renderApp({ accounts, hash: '#/admin' });
    const section = await screen.findByRole('region', { name: 'Accounts never used' });
    await user.click(within(section).getByRole('button', { name: 'Disable 2 account(s)…' }));
    const ask = within(section).getByRole('group', { name: 'Disable 2 account(s)?' });
    expect(ask).toHaveTextContent(
      'Disable at most 2 user account(s) never used (no outcomes, favourites or introduction)',
    );
    expect(accounts.bulks).toEqual([]);
    await user.click(within(ask).getByRole('button', { name: 'Disable 2 account(s)' }));
    expect(await within(section).findByText('Disabled 2 account(s).')).toBeVisible();
    expect(accounts.bulks).toHaveLength(1);
    expect(accounts.bulks[0]?.action).toBe('disable');
    expect(accounts.accounts.filter((a) => a.disabled).map((a) => a.username)).toEqual([
      'second',
      'third',
    ]);
  });
});
