import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { amsterdamToEpoch } from '../domain/time.ts';
import { SAMPLE_STATUS } from '../test/fixtures.ts';
import { renderApp } from '../test/helpers.tsx';
import { fixtureEngine } from '../test/server.ts';

/** The server reporting a five-day timetable (Mon 14 – Fri 18 Dec 2026). */
function fiveDayEngine() {
  return fixtureEngine({
    status: {
      ...SAMPLE_STATUS,
      timetable: {
        ...SAMPLE_STATUS.timetable,
        serviceDates: ['20261214', '20261215', '20261216', '20261217', '20261218'],
      },
    },
  });
}

async function pickStations(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByLabelText('From'));
  await user.keyboard('schied');
  await user.click(await screen.findByRole('option', { name: /Schiedam Centrum/ }));
  await user.click(screen.getByLabelText('To'));
  await user.keyboard('ut');
  await user.click(await screen.findByRole('option', { name: /Utrecht Centraal/ }));
}

describe("the server's timetable days on the search screen", () => {
  it('shows the covered days from /api/status as the days to pick from', async () => {
    await renderApp({ engine: fiveDayEngine() });
    expect(
      await screen.findByText('Timetable on your server: Mon 14 Dec – Fri 18 Dec.'),
    ).toBeInTheDocument();
    const days = within(screen.getByRole('radiogroup', { name: 'Day' }))
      .getAllByRole('radio')
      .map((r) => r.closest('label')?.textContent);
    expect(days).toEqual([
      'Now',
      'Today, Mon 14 Dec',
      'Tomorrow, Tue 15 Dec',
      'Wed 16 Dec',
      'Thu 17 Dec',
      'Fri 18 Dec',
    ]);
  });

  it('refuses a departure on a day the timetable does not cover, without asking', async () => {
    const user = userEvent.setup();
    const engine = fixtureEngine({
      status: {
        ...SAMPLE_STATUS,
        timetable: { ...SAMPLE_STATUS.timetable, serviceDates: ['20261214'] },
      },
    });
    await renderApp({ engine });
    await pickStations(user);
    await user.click(screen.getByRole('radio', { name: /Tomorrow/ }));
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The timetable on your server covers Mon 14 Dec. Choose a departure on one of those days.',
    );
    expect(engine.searches).toHaveLength(0);
  });

  it('says the timetable has run out when "leave now" is past it', async () => {
    const user = userEvent.setup();
    await renderApp({ engine: fiveDayEngine(), now: () => amsterdamToEpoch(2026, 12, 20, 9, 0) });
    await pickStations(user);
    await user.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'covers Mon 14 Dec – Fri 18 Dec only. Its worker builds a new one every night: check the server.',
    );
  });

  it('says when the server has no timetable yet', async () => {
    await renderApp({
      engine: fixtureEngine({
        status: {
          ...SAMPLE_STATUS,
          engineState: 'no-data',
          engineReady: false,
          snapshotId: '',
          timetable: { ...SAMPLE_STATUS.timetable, source: 'missing', serviceDates: [] },
        },
      }),
    });
    expect(
      await screen.findByText(/Your Sprinter server has no timetable yet/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Timetable on your server:/)).toBeNull();
  });
});
