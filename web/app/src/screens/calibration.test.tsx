// Learning from your outcomes: History's "where you beat the model", the Settings section and
// the learned correction in the transfer detail.
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { SearchView, TransferLeg } from '@sprinter/contracts';
import {
  correctionText,
  learnedNote,
  outcomesText,
  platformNameText,
  speedText,
  tallyText,
  verdictOf,
  versusText,
} from '../domain/calibration.ts';
import { ApiFailure } from '../engine/http.ts';
import {
  BEST_BET,
  freshStore,
  renderApp,
  SAMPLE,
  SAMPLE_NOW,
  saveSearch,
} from '../test/helpers.tsx';
import { EMPTY_CALIBRATION, LEARNED_CALIBRATION, memoryOutcomes } from '../test/server.ts';

describe('calibration wording', () => {
  it('says what was learned in plain words', () => {
    expect(speedText(0.92)).toBe('×0.92 (8 % faster than the model)');
    expect(speedText(1.18)).toBe('×1.18 (18 % slower than the model)');
    expect(speedText(1.002)).toBe('×1 (as the model)');
    expect(outcomesText(1)).toBe('1 outcome');
    expect(outcomesText(6.84)).toBe('6.8 outcomes');
    expect(outcomesText(23.6)).toBe('24 outcomes');
    expect(versusText(-8.4, 5)).toBe('8 s faster than the model (median of 5 with seconds noted)');
    expect(versusText(12, 2)).toBe('12 s slower than the model (median of 2 with seconds noted)');
    expect(versusText(1, 3)).toBe('about as fast as the model (median of 3 with seconds noted)');
    expect(versusText(null, 0)).toBe('no seconds noted, so no comparison with the model');
    expect([-3, -2.9, 2.9, 3, null].map(verdictOf)).toEqual([
      'beat',
      'even',
      'even',
      'behind',
      'unknown',
    ]);
    expect(tallyText({ outcomes: 1, room: 1, just: 0, missed: 0 })).toBe(
      '1 outcome: 1 room to spare, 0 just made it, 0 missed',
    );
    const peak = { bucket: 'weekday-peak', outcomes: 7, effectiveOutcomes: 6.8 } as const;
    expect(correctionText({ ...peak, correctionS: -6.2 })).toBe(
      '−6 s on weekday peak (from 6.8 outcomes)',
    );
    expect(correctionText({ ...peak, bucket: 'weekend', correctionS: 14.6 })).toBe(
      '+15 s on weekend (from 6.8 outcomes)',
    );
    expect(correctionText({ ...peak, correctionS: 0.2 })).toBe(
      '0 s on weekday peak (from 6.8 outcomes)',
    );
    expect(platformNameText({ id: 'x', code: '5a', mode: 'rail' })).toBe('platform 5a');
    expect(platformNameText({ id: 'm', code: null, mode: 'metro' })).toBe('metro platform');
    expect(platformNameText({ id: 't', code: null, mode: 'tram' })).toBe('tram stop');
    expect(platformNameText({ id: 'ta', code: 'A', mode: 'tram' })).toBe('stop A');
    expect(platformNameText({ id: 'b', code: null, mode: 'bus' })).toBe('bus stop');
    expect(platformNameText({ id: 'bb', code: 'B', mode: 'bus' })).toBe('stop B');
    expect(platformNameText({ id: 'r', code: null, mode: 'rail' })).toBe('platform ?');
    expect(platformNameText({ id: 'gone', code: null, mode: null })).toBe('platform ? (gone)');
    expect(learnedNote(null)).toBe('none for this transfer');
    expect(learnedNote(undefined)).toBe('none for this transfer');
    expect(
      learnedNote({
        speedFactor: 0.934,
        speedOutcomes: 24.4,
        pairCorrectionS: -5.4,
        pairOutcomes: 6,
      }),
    ).toBe(
      'learned from your outcomes: speed ×0.93 from 24 outcomes; this pair −5 s from 6 outcomes',
    );
    expect(
      learnedNote({ speedFactor: 1.1, speedOutcomes: 3, pairCorrectionS: 8, pairOutcomes: 1 }),
    ).toBe('learned from your outcomes: speed ×1.1 from 3 outcomes; this pair +8 s from 1 outcome');
    expect(
      learnedNote({ speedFactor: 1.1, speedOutcomes: 3, pairCorrectionS: 0, pairOutcomes: 0 }),
    ).toBe('learned from your outcomes: speed ×1.1 from 3 outcomes');
  });
});

describe('history: where you beat the model', () => {
  it('shows per station and platform pair your outcomes, the comparison and the correction', async () => {
    const outcomes = memoryOutcomes([], LEARNED_CALIBRATION);
    await renderApp({ hash: '#/history', outcomes });
    const summary = await screen.findByRole('region', { name: 'Where you beat the model' });
    expect(
      await within(summary).findByText(/Searches use what your server learned from 12 outcomes/),
    ).toBeInTheDocument();
    const rotterdam = within(summary)
      .getByRole('heading', { name: 'Rotterdam Centraal' })
      .closest('li')!;
    expect(rotterdam).toHaveClass('beat-beat');
    expect(
      within(rotterdam).getAllByText('8 s faster than the model (median of 5 with seconds noted)'),
    ).toHaveLength(2); // the station and its one pair
    expect(within(rotterdam).getByText('platform 6 → platform 14')).toBeInTheDocument();
    expect(
      within(rotterdam).getByText('Learned correction: −6 s on weekday peak (from 6.8 outcomes)'),
    ).toBeInTheDocument();
    const utrecht = within(summary)
      .getByRole('heading', { name: 'Utrecht Centraal' })
      .closest('li')!;
    expect(utrecht).toHaveClass('beat-behind');
    expect(within(utrecht).getByText('platform ? (ut-x) → platform 18')).toBeInTheDocument();
    expect(
      within(utrecht).getByText('no seconds noted, so no comparison with the model'),
    ).toBeInTheDocument();
    expect(within(utrecht).getAllByText('Learned correction: none yet')).toHaveLength(2);
    // The list of outcomes stays.
    expect(screen.getByRole('heading', { name: 'Your outcomes' })).toBeInTheDocument();
  });

  it('says which outcomes were not used for learning, and when what was learned was refused', async () => {
    const outcomes = memoryOutcomes([], {
      ...LEARNED_CALIBRATION,
      inUse: false,
      refused: true,
      leftOut: [
        { reason: 'no-profile-estimate', outcomes: 3 },
        { reason: 'implausible', outcomes: 1 },
      ],
    });
    await renderApp({ hash: '#/history', outcomes });
    const summary = await screen.findByRole('region', { name: 'Where you beat the model' });
    expect(
      await within(summary).findByText(
        "Not used for learning: 3 outcomes logged without your profile's estimate.",
      ),
    ).toBeInTheDocument();
    expect(
      within(summary).getByText(
        'Not used for learning: 1 outcome that would mean a walk under 0 s or over 10 minutes.',
      ),
    ).toBeInTheDocument();
    expect(within(summary).getByText(/did not pass its checks/)).toBeInTheDocument();
  });

  it('says when learning is off or nothing was learned, and when the summary fails', async () => {
    const off = memoryOutcomes([], {
      ...LEARNED_CALIBRATION,
      inUse: false,
      settings: { enabled: false, learnFrom: null },
      updating: true,
    });
    const { unmount } = await renderApp({ hash: '#/history', outcomes: off });
    expect(
      await screen.findByText(/Learning is off \(Settings\): searches use the model as it is/),
    ).toBeInTheDocument();
    expect(screen.getByText(/learning from your latest changes/)).toBeInTheDocument();
    unmount();

    const { unmount: unmount2 } = await renderApp({
      hash: '#/history',
      outcomes: memoryOutcomes(),
    });
    expect(await screen.findByText(/Nothing learned yet/)).toBeInTheDocument();
    expect(screen.getByText('No outcomes yet.')).toBeInTheDocument();
    unmount2();

    const failing = memoryOutcomes();
    failing.calibration = () => Promise.reject(new ApiFailure('timeout', 'It did not answer.'));
    await renderApp({ hash: '#/history', outcomes: failing });
    expect(
      await screen.findByText('The summary could not be loaded: It did not answer.'),
    ).toBeInTheDocument();
    expect(await screen.findByText(/Nothing logged yet/)).toBeInTheDocument();
  });
});

describe('settings: learning from your outcomes', () => {
  it('shows the status and speed factors, switches learning and resets it', async () => {
    const user = userEvent.setup();
    const outcomes = memoryOutcomes([], {
      ...LEARNED_CALIBRATION,
      settings: { enabled: true, learnFrom: SAMPLE_NOW - 86400 },
    });
    await renderApp({ hash: '#/settings', outcomes });
    const section = await screen.findByRole('region', { name: 'Learning from your outcomes' });
    expect(
      await within(section).findByText(
        'On: searches use what was learned from 12 of your 13 outcomes (12 outcomes after ageing).',
      ),
    ).toBeInTheDocument();
    expect(
      within(section).getByText(
        'Shared factor: ×0.96 (4 % faster than the model), from 12 outcomes',
      ),
    ).toBeInTheDocument();
    expect(
      within(section).getByText('Running: ×0.92 (8 % faster than the model), from 12 outcomes'),
    ).toBeInTheDocument();
    expect(within(section).queryByText(/^Relaxed:/)).toBeNull(); // no outcomes of its own
    expect(within(section).getByText(/Learning from outcomes logged since/)).toBeInTheDocument();
    expect(
      within(section).getByText(
        'Not used for learning: 1 outcome where live data named a platform the current timetable does not know.',
      ),
    ).toBeInTheDocument();

    const toggle = within(section).getByRole('checkbox', {
      name: 'Plan with what was learned from my outcomes',
    });
    expect(toggle).toBeChecked();
    await user.click(toggle);
    expect(
      await within(section).findByText('Learning off: searches will use the model as it is.'),
    ).toBeInTheDocument();
    expect(outcomes.settingsWrites).toEqual([{ enabled: false, learnFrom: SAMPLE_NOW - 86400 }]);
    await waitFor(() => expect(toggle).not.toBeChecked());

    await user.click(within(section).getByRole('button', { name: 'Reset learning' }));
    await user.click(within(section).getByRole('button', { name: 'Cancel' }));
    expect(outcomes.settingsWrites).toHaveLength(1);
    await user.click(within(section).getByRole('button', { name: 'Reset learning' }));
    await user.click(
      within(section).getByRole('button', { name: 'Reset: learn only from new outcomes' }),
    );
    expect(
      await within(section).findByText(
        'Learning reset: only outcomes logged from now on count. Your outcomes are kept.',
      ),
    ).toBeInTheDocument();
    expect(outcomes.settingsWrites[1]).toEqual({ enabled: false, learnFrom: SAMPLE_NOW });
  });

  it('says when nothing was learned yet, and when the server refuses a change', async () => {
    const user = userEvent.setup();
    const outcomes = memoryOutcomes([], EMPTY_CALIBRATION);
    await renderApp({ hash: '#/settings', outcomes });
    const section = await screen.findByRole('region', { name: 'Learning from your outcomes' });
    expect(await within(section).findByText(/On\. Nothing learned yet/)).toBeInTheDocument();
    expect(within(section).queryByText(/speed factors/i)).toBeNull();
    outcomes.failure = new ApiFailure('unavailable', 'Your server is busy.');
    await user.click(within(section).getByRole('checkbox'));
    expect(
      await within(section).findByText('Not changed: Your server is busy.'),
    ).toBeInTheDocument();
    expect(within(section).getByRole('checkbox')).toBeChecked(); // the refusal undoes it
  });

  it('says when what was learned was refused', async () => {
    const outcomes = memoryOutcomes([], { ...LEARNED_CALIBRATION, inUse: false, refused: true });
    await renderApp({ hash: '#/settings', outcomes });
    const section = await screen.findByRole('region', { name: 'Learning from your outcomes' });
    expect(
      await within(section).findByText(
        'On. What was learned did not pass its checks, so searches use the model as it is.',
      ),
    ).toBeInTheDocument();
  });

  it('shows why what was learned could not be loaded', async () => {
    const outcomes = memoryOutcomes();
    outcomes.calibration = () =>
      Promise.reject(new ApiFailure('unavailable', 'The outcome log failed.'));
    await renderApp({ hash: '#/settings', outcomes });
    const section = await screen.findByRole('region', { name: 'Learning from your outcomes' });
    expect(await within(section).findByRole('alert')).toHaveTextContent('The outcome log failed.');
  });
});

describe('transfer detail: the learned correction', () => {
  const at = (view: SearchView): TransferLeg =>
    view.result.aggressive[BEST_BET]!.legs[1] as TransferLeg;

  it('says what the learned correction rests on, or that there is none', async () => {
    const store = await freshStore();
    await saveSearch(store);
    const { unmount } = await renderApp({ store, hash: `#/bet/${BEST_BET}/transfer/1` });
    const row = (await screen.findByText('Learned correction')).closest('tr')!;
    expect(row).toHaveTextContent('(none for this transfer)');
    unmount();

    const leg = at(SAMPLE);
    const learned = {
      speedFactor: 0.93,
      speedOutcomes: 24,
      pairCorrectionS: -5,
      pairOutcomes: 6,
    };
    const calibrated: SearchView = {
      ...SAMPLE,
      calibration: { used: true, outcomes: 24 },
      result: {
        ...SAMPLE.result,
        aggressive: SAMPLE.result.aggressive.map((it, b) =>
          b !== BEST_BET
            ? it
            : {
                ...SAMPLE.result.aggressive[BEST_BET]!,
                legs: SAMPLE.result.aggressive[BEST_BET]!.legs.map((l, i) =>
                  i === 1
                    ? {
                        ...leg,
                        needed: {
                          ...leg.needed,
                          learned,
                          breakdown: { ...leg.needed.breakdown, calibration: -8 },
                        },
                      }
                    : l,
                ),
              },
        ),
      },
    };
    const store2 = await freshStore();
    await saveSearch(store2, calibrated);
    await renderApp({ store: store2, hash: `#/bet/${BEST_BET}/transfer/1` });
    const learnedRow = (await screen.findByText('Learned correction')).closest('tr')!;
    expect(learnedRow).toHaveTextContent(
      'learned from your outcomes: speed ×0.93 from 24 outcomes; this pair −5 s from 6 outcomes',
    );
    expect(learnedRow).toHaveTextContent('-8 s');
  });

  it('records when the inbound train arrived with a logged outcome', async () => {
    const user = userEvent.setup();
    const store = await freshStore();
    await saveSearch(store);
    const { outcomes } = await renderApp({ store, hash: `#/bet/${BEST_BET}/transfer/1` });
    await user.click(await screen.findByRole('button', { name: 'Log outcome' }));
    await user.click(screen.getByRole('button', { name: 'Room to spare' }));
    await screen.findByText('Logged: Room to spare.');
    const [stored] = [...outcomes.items.values()];
    const ride = SAMPLE.result.aggressive[BEST_BET]!.legs[0]!;
    expect(ride.kind).toBe('ride');
    expect(stored?.record.transfer.inbound_arrival).toBe(ride.kind === 'ride' ? ride.arrival : -1);
  });
});
